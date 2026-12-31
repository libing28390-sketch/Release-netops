from contextlib import contextmanager
from fastapi import APIRouter, HTTPException, Body, Query, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from collections.abc import Mapping
from datetime import datetime, timezone
import asyncio, json, logging, re, socket, time, uuid
from typing import Any, Literal, Optional
from database import _USE_PG, get_db_connection
from services.audit_service import log_audit_event
from services.cmdb_version_service import bump_read_versions
from services.device_health_service import annotate_devices_with_health, normalize_hardware_status
from services.site_identity_service import canonical_site_name
from services.operational_data_service import collect_operational_data
from services.platform_identification_service import _canonical_vendor
from services.platform_registry_service import PLATFORM_CATALOG_METADATA, list_platform_vendor_names
from services import tag_service
from core.crypto import encrypt_credential, decrypt_credential
from core.rbac import authorize_resource, is_global_administrator, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate, enforce_device_site_scope, enforce_loaded_resource
from services.vault_service import resolve_device_credentials, resolve_collector_credentials, write_credentials as vault_write, vault_available
from services.snmp_mib_service import (
    list_mibs_page, get_mib_repository_stats, count_mib_nodes, list_mib_node_vendors,
    get_mib_detail, delete_mib, search_mib_nodes,
)
from services.librenms_mib_service import VENDOR_DIR_MAP, import_mibs_from_directory, LIBRENMS_BUNDLE_DIR, MIBS_DIR
from services.librenms_rule_service import sync_rules_from_repository
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from services.snmp_counter_service import serialize_counter_value
from services.snmp_vendor_registry import ASSET_NETWORK_VENDORS, ASSET_SECURITY_VENDORS
from services.snmp_preset_service import seed_builtin_mibs, reset_builtin_mibs
from drivers.ssh_compat import build_ssh_error_guidance, get_ssh_error_code, normalize_ssh_algorithm_profile
_logger = logger = logging.getLogger(__name__)
router = APIRouter()
_SNMP_VERSION_ALIASES = {'1': '1', 'v1': '1', '2': '2c', '2c': '2c', 'v2c': '2c', '3': '3', 'v3': '3', 'snmpv3': '3'}
_VENDOR_PLATFORM_RULES = (
    (('cisco',), 'Cisco'), (('huawei', 'vrp'), 'Huawei'), (('h3c', 'comware'), 'H3C'),
    (('arista',), 'Arista'), (('juniper', 'junos'), 'Juniper'), (('ruijie', 'rgos'), 'Ruijie'),
    (('zte', 'zxros', 'rosng'), 'ZTE'), (('maipu', 'mypower'), 'Maipu'),
    (('dptech', 'conplat'), 'DPTech'), (('raisecom', 'ros'), 'Raisecom'),
)
_AUTOMATION_PLATFORM_VENDOR_MAP = {
    'cisco_ios': 'Cisco', 'cisco_xe': 'Cisco', 'cisco_nxos': 'Cisco', 'cisco_xr': 'Cisco', 'cisco_asa': 'Cisco', 'cisco_iosxe': 'Cisco',
    'huawei_vrp': 'Huawei', 'huawei_yunshan': 'Huawei',
    'h3c_comware': 'H3C', 'h3c_comware_v3': 'H3C', 'arista_eos': 'Arista', 'juniper_junos': 'Juniper',
}
_AUTOMATION_PLATFORM_ALIASES = {
    **dict.fromkeys(('cisco', 'ios'), 'cisco_ios'),
    **dict.fromkeys(('iosxe', 'cisco_iosxe', 'ios-xe'), 'cisco_xe'),
    **dict.fromkeys(('nxos', 'nexus'), 'cisco_nxos'),
    **dict.fromkeys(('iosxr', 'cisco_iosxr', 'ios-xr'), 'cisco_xr'),
    **dict.fromkeys(('asa',), 'cisco_asa'),
    **dict.fromkeys(('huawei', 'vrp', 'ce', 'ce_vrp', 'ne'), 'huawei_vrp'),
    **dict.fromkeys(('h3c', 'comware'), 'h3c_comware'),
    **dict.fromkeys(('juniper', 'junos'), 'juniper_junos'),
    **dict.fromkeys(('arista', 'eos'), 'arista_eos'),
    **dict.fromkeys(('ruijie', 'rgos'), 'ruijie_rgos'),
}
_AUTOMATION_PLATFORM_LABEL_ALIASES = {
    **dict.fromkeys(('思科 ios', 'cisco ios'), 'cisco_ios'),
    **dict.fromkeys(('思科 ios-xe', 'cisco ios-xe', 'cisco ios xe'), 'cisco_xe'),
    **dict.fromkeys(('思科 nx-os', 'cisco nx-os'), 'cisco_nxos'),
    **dict.fromkeys(('思科 ios-xr', 'cisco ios-xr', 'cisco ios xr'), 'cisco_xr'),
    **dict.fromkeys(('思科 asa', 'cisco asa'), 'cisco_asa'),
    **dict.fromkeys(('华为 vrpv5', 'huawei vrpv5'), 'huawei_vrp'),
    **dict.fromkeys(('yunshan', 'yunshanos', 'yunshan os', 'huawei_yunshan_os', 'yunshan_os', 'huawei yunshan os', '华为 yunshan os（云杉）', '华为 yunshan os (云杉)', '华为 yunshanos'), 'huawei_yunshan'),
    **dict.fromkeys(('华三 comware v3', '华三 comware v5', '华三 comware v7', '华三 comware v9', 'h3c comware', 'h3c comware v3', 'h3c comware v5', 'h3c comware v7', 'h3c comware v9', 'hp_comware'), 'h3c_comware'),
    **dict.fromkeys(('阿里斯塔 eos', 'arista eos'), 'arista_eos'),
    **dict.fromkeys(('瞻博 junos', 'juniper junos'), 'juniper_junos'),
}
_ONBOARDING_TRANSITIONS = {'pending_credentials': {'credentials_set'}, 'credentials_set': {'verified', 'pending_credentials'}, 'verified': {'active', 'pending_credentials'}, 'active': {'pending_credentials'}}
_ROLE_PWD_COLS = {'normal': 'normal_password', 'admin': 'admin_password', 'enable': 'enable_password'}
_DEVICE_SITE_EXPR = "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))"
_ASSET_TYPE_EXPR = "(CASE WHEN pa.asset_type IS NOT NULL THEN pa.asset_type ELSE 'network_device' END)"
_UNASSIGNED_SITE_TOKENS = frozenset({'Unassigned', 'Ungrouped', '未分组', '未分配', '__unassigned__'})
_SSH_OP_ERR_MSGS = {
    'legacy_ssh_algorithms': '{lbl} 的 SSH 算法较旧，兼容重试后仍未完成协商。',
    'ssh_authentication_failed': '{lbl} 可达，但 SSH 认证被拒绝。请检查账号密码或 AAA/VTY 配置。',
    'ssh_transport_timeout': '{lbl} 管理地址可达，但 SSH 会话建立或读取超时。',
    'ssh_transport_unreachable': '{lbl} IP/TCP 可达性检查后，SSH 传输层未正常建立。',
    'ssh_host_key_untrusted': '{lbl} SSH 主机密钥未登记或与已登记指纹不一致。',
}
_librenms_sync_state: dict[str, Any] = {"running": False, "progress": "idle", "run_id": None, "started_at": None}

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _rollback_quiet(conn) -> None:
    try:
        conn.rollback()
    except Exception:
        pass
@contextmanager
def _savepoint(conn, name: str):
    sp_active = False
    if _USE_PG and not getattr(conn, "autocommit", False):
        conn.execute(f"SAVEPOINT {name}")
        sp_active = True
    try:
        yield
        if sp_active:
            conn.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:
        if sp_active:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
                conn.execute(f"RELEASE SAVEPOINT {name}")
            except Exception:
                pass
        raise
def _require_auth_user(user) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail='Authentication required')
    return user
def _enforce_device_row_scope(conn, user, row: dict, action: str) -> dict:
    auth_user = _require_auth_user(user)
    scoped = {
        **row,
        'device_id': row.get('device_id') or row.get('id'),
        'site_id': row.get('resolved_site_id') if 'resolved_site_id' in row else (row.get('site_id') or ''),
        'site_tenant_id': row.get('site_tenant_id') or row.get('tenant_id') or 'tenant-default',
    }
    return enforce_loaded_resource(auth_user, scoped, 'asset', action, conn=conn)
def _gone(code: str, message: str):
    raise HTTPException(status_code=410, detail={"code": code, "message": message})
def _trigger_monitoring_sync() -> None:
    try:
        from services.collector_sync_service import trigger_async_monitoring_sync
        trigger_async_monitoring_sync()
    except Exception:
        pass
def _audit(event_type: str, summary: str, *, category: str = 'inventory', severity: str = 'medium', status: str = 'success', actor_username: str = 'admin', actor_role: str = 'Administrator', target_type: str = 'device', target_id: str | None = None, target_name: str | None = None, device_id: str | None = None, details: dict | None = None, conn=None) -> None:
    kw: dict[str, Any] = dict(event_type=event_type, category=category, severity=severity, status=status, summary=summary, actor_username=actor_username, actor_role=actor_role, target_type=target_type, target_id=target_id)
    for k, v in (('target_name', target_name), ('device_id', device_id), ('details', details), ('conn', conn)):
        if v is not None:
            kw[k] = v
    log_audit_event(**kw)
def _load_device(conn, device_id: str, user=None, *, scope_fn=None) -> dict:
    row = conn.execute('SELECT * FROM devices WHERE id = ?', (device_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Device not found')
    dev = dict(row)
    if scope_fn is not None:
        scope_fn(user, dev)
    return dev
def _upsert_device_credentials(conn, device_id: str, payload: dict, *, existing_row: dict | None = None, existing_cred_id: str = '', include_snmp: bool = True) -> tuple[str, str, str]:
    cred_source = (payload.get('credential_source') or (existing_row.get('credential_source') if existing_row else None) or 'local').lower()
    vault_path = (payload.get('vault_path') if 'vault_path' in payload else ((existing_row.get('vault_path') if existing_row else '') or '')) or ''
    if cred_source == 'vault' and vault_available() and vault_path:
        base = resolve_device_credentials(existing_row) if existing_row else {}
        keys = ('username', 'password', 'enable_password', 'priv_username') + (('normal_username', 'normal_password', 'admin_username', 'admin_password', 'snmp_community') if include_snmp else ())
        vault_write(vault_path, {k: payload.get(k) or base.get(k, '') for k in keys})
        return cred_source, vault_path, existing_cred_id
    username = payload.get('username') or payload.get('normal_username') or payload.get('admin_username') or (existing_row.get('username') if existing_row and not include_snmp else '') or ''
    sub_pwd, sub_en, sub_snmp = payload.get('password'), payload.get('enable_password'), (payload.get('snmp_community') if include_snmp else None)
    raw_pwd = sub_pwd or payload.get('normal_password') or payload.get('admin_password') or ''
    enc_pwd, enc_en, enc_snmp = (encrypt_credential(raw_pwd) if raw_pwd else ''), (encrypt_credential(sub_en) if sub_en else ''), (encrypt_credential(sub_snmp) if sub_snmp else '')
    cred_id = existing_cred_id or ''
    if cred_id:
        crow = conn.execute('SELECT username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ?', (cred_id,)).fetchone()
        vals = [username or (crow['username'] if crow else ''), enc_pwd if sub_pwd not in (None, '') else (crow['encrypted_password'] if crow else ''), enc_en if sub_en not in (None, '') else (crow['enable_password'] if crow else '')]
        sql = 'UPDATE credentials SET username = ?, encrypted_password = ?, enable_password = ?' + (', snmp_community = ?' if include_snmp else '') + ' WHERE id = ?'
        if include_snmp:
            vals.append(enc_snmp if sub_snmp not in (None, '') else (crow['snmp_community'] if crow else ''))
        conn.execute(sql, (*vals, cred_id))
    else:
        cred_id = f"cred-{uuid.uuid4().hex[:12]}"
        cname = f"cred-{payload.get('hostname') or (existing_row.get('hostname') if existing_row else device_id)}-{device_id[:8]}"
        conn.execute('INSERT INTO credentials (id, credential_name, credential_type, username, encrypted_password, enable_password, snmp_community, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (cred_id, cname, 'ssh_password', username, enc_pwd, enc_en, enc_snmp, datetime.now(timezone.utc).isoformat()))
    return cred_source, vault_path, cred_id
@router.api_route("/platform-registry/snmp-metric-profiles", methods=["GET", "POST", "PUT", "DELETE"])
@router.api_route("/platform-registry/snmp-metric-profiles/{legacy_path:path}", methods=["GET", "POST", "PUT", "DELETE"])
def reject_custom_snmp_metric_profiles(legacy_path: str = "", user=require_role("Operator")):
    _gone("LIBRENMS_RULES_ONLY", "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle.")
@router.get("/platform-registry/mibs/presets/models")
@router.get("/platform-registry/mibs/auto-match")
def reject_local_snmp_model_presets(user=require_role("Viewer")):
    _gone("LIBRENMS_RULES_ONLY", "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic.")
def _snmp_request_transport(snmp_credentials: Mapping[str, Any], requested_version: Any = None) -> tuple[str, str | Mapping[str, Any]]:
    cfg_key, req_key = str(snmp_credentials.get('version') or '').strip().casefold(), str(requested_version or '').strip().casefold()
    cfg_ver, req_ver = _SNMP_VERSION_ALIASES.get(cfg_key), _SNMP_VERSION_ALIASES.get(req_key)
    if (cfg_key and cfg_ver is None) or (req_key and req_ver is None):
        raise HTTPException(status_code=400, detail=f"{'Configured' if cfg_key and cfg_ver is None else 'Requested'} SNMP version is unsupported")
    if cfg_ver == '3':
        err = str(snmp_credentials.get('configuration_error') or '').strip()
        if err or not bool(snmp_credentials.get('configured', snmp_credentials.get('username'))):
            raise HTTPException(status_code=400, detail=f"Bound SNMPv3 credential profile is incomplete ({err or 'profile_missing'})")
        return '3', snmp_credentials
    if req_ver == '3':
        raise HTTPException(status_code=400, detail='SNMP version 3 requires a bound SNMPv3 credential profile')
    if not (community := str(snmp_credentials.get('community') or '').strip()):
        raise HTTPException(status_code=400, detail='Matched asset has no usable SNMP credentials configured')
    return req_ver or cfg_ver or '2c', community
def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')
def _tenant_id_from_authenticated_user(user: dict) -> str:
    return tenant_id_for_write(user=user)
def _assert_operational_data_device_scope(user: dict, device: dict) -> None:
    did, uten, dten = str(device.get('id') or ''), str(user.get('tenant_id') or '').strip(), str(device.get('tenant_id') or '').strip()
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user) and (not uten or not dten or uten != dten):
        raise HTTPException(status_code=403, detail={'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Device belongs to another or unscoped tenant', 'device_id': did})
    if not authorize_resource(user, 'command', 'execute', tenant_id=dten, site_id=str(device.get('site_id') or device.get('site') or '').strip(), device_group_id=str(device.get('device_group_id') or '').strip()):
        raise HTTPException(status_code=403, detail={'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Insufficient permission for this device scope', 'resource_type': 'command', 'device_id': did})
def _vendor_from_platform(platform: str) -> str:
    p = (platform or '').lower()
    return next((v for toks, v in _VENDOR_PLATFORM_RULES if any(t in p for t in toks)), '')
def _mib_vendor_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())
def _platform_mib_vendor_map(platform_vendors: list[str]) -> dict[str, str]:
    allowed = {**{_mib_vendor_token(n): n for n in platform_vendors if str(n or '').strip()}, "standard": "Standard"}
    for k, v in VENDOR_DIR_MAP.items():
        if (c := allowed.get(_mib_vendor_token(v))):
            allowed[_mib_vendor_token(k)] = c
    return allowed
def _librenms_mib_sync_vendors(platform_vendors: list[str]) -> list[str]:
    merged, seen = [], set()
    for v in (*platform_vendors, *ASSET_SECURITY_VENDORS):
        if (val := str(v or "").strip()) and (tok := _mib_vendor_token(val)) not in seen:
            merged.append(val); seen.add(tok)
    return merged
def _resolve_platform_binding(conn, platform_profile_id: object, fallback_platform: object, *, existing: dict | None = None, clear_existing: bool = False, device_vendor: object = None) -> tuple[str, str, str, int]:
    ex_pid, sub_pid = (str(existing.get('platform_profile_id') or '').strip() if existing is not None else ''), str(platform_profile_id or '').strip()
    if ex_pid:
        if clear_existing:
            raise HTTPException(status_code=409, detail={'code': 'PLATFORM_BINDING_LOCKED', 'message': 'Existing device platform binding cannot be cleared through ordinary device update; use the administrator platform binding unbind endpoint.'})
        if sub_pid and sub_pid != ex_pid:
            raise HTTPException(status_code=409, detail={'code': 'PLATFORM_BINDING_LOCKED', 'message': 'Existing device platform binding cannot be replaced through ordinary device update; use the administrator platform binding endpoint.'})
        platform_profile_id = sub_pid or ex_pid
    submitted = platform_profile_id or (existing.get('platform_profile_id') if existing is not None and not clear_existing else None)
    if (pid := str(submitted or '').strip()):
        prof = conn.execute('SELECT id, platform_code, vendor, status FROM platform_profiles WHERE id = ?', (pid,)).fetchone()
        if not prof:
            raise HTTPException(status_code=400, detail='Platform profile not found')
        if str(prof['status'] or '').upper() == 'ARCHIVED':
            raise HTTPException(status_code=400, detail='Archived platform profiles cannot be assigned to devices')
        dv, tv = _canonical_vendor(device_vendor) or _canonical_vendor(fallback_platform), _canonical_vendor(prof['vendor'] if hasattr(prof, 'keys') and 'vendor' in prof.keys() else '')
        if dv and tv and dv != tv:
            raise HTTPException(status_code=409, detail='Device vendor and target platform vendor must match')
        return (str(prof['platform_code']), pid, str(existing.get('platform_source') or 'MANUAL'), int(existing.get('platform_locked') or 0)) if ex_pid else (str(prof['platform_code']), pid, 'MANUAL', 0)
    from services.platform_registry_service import normalize_platform_code
    platform = normalize_platform_code(str(fallback_platform or '').strip()) or 'cisco_ios'
    return (platform, str(existing.get('platform_profile_id') or ''), str(existing.get('platform_source') or 'LEGACY'), int(existing.get('platform_locked') or 0)) if (existing is not None and not submitted and not clear_existing) else (platform, '', 'LEGACY', 0)
def _record_instant_execution(device_id: str, name: str, commands: list[str], status: str, platform: str = 'unknown', error: str = '', output: str = '', result_payload: dict | None = None, device_info: dict | None = None):
    derived_cmds, out_parts = list(commands or []), []
    if result_payload and isinstance(result_payload.get('categories'), list):
        for cat in result_payload['categories']:
            if not isinstance(cat, dict):
                continue
            ck = cat.get('key') or ''
            derived_cmds.extend(cmd for cmd in (cat.get('commands') or []) if cmd and cmd not in derived_cmds)
            out_parts.extend(f"{(f'# {ck}: ' if ck else '# ')}{ro.get('command') or ''}\n{ro.get('output') or ''}".rstrip() for ro in (cat.get('raw_outputs') or []) if isinstance(ro, dict))
            if not cat.get('success', True) and cat.get('error'):
                out_parts.append(f"# ERROR [{ck}]: {cat['error']}")
    if out_parts and not output:
        output = '\n\n'.join(out_parts).strip()
    if not output and result_payload:
        try:
            output = json.dumps(result_payload, ensure_ascii=False, indent=2)
        except Exception:
            output = ''
    from services.pam_audit_service import redact_command_input, redact_output
    from services.playbook_output_service import protect_output
    safe_cmds = [redact_command_input(c) for c in (derived_cmds or list(commands or []))]
    safe_err, _ = redact_output(error or '')
    safe_out, _ = redact_output(output or error or ('' if status == 'completed' else 'Unknown error'))
    enc_out, placeholder, expiry, _ = protect_output({'execute': {'success': status == 'completed', 'output': safe_out, 'commands': safe_cmds}})
    with _db() as conn:
        try:
            eid, now, ok = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat(), int(status == 'completed')
            conn.execute('INSERT INTO playbook_executions (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, created_at, updated_at, total_devices, success_count, failed_count) VALUES (' + ', '.join('?' * 16) + ')', (eid, 'instant', name, platform, json.dumps([device_id]), '{}', status, 0, 'admin', 1, json.dumps({'execute': safe_cmds}), now, now, 1, ok, 1 - ok))
            conn.execute('INSERT INTO execution_device_results (id, execution_id, device_id, hostname, ip_address, status, error_message, phases_json, phases_encrypted, raw_output_expires_at, started_at, completed_at) VALUES (' + ', '.join('?' * 12) + ')', (str(uuid.uuid4()), eid, device_id, (device_info or {}).get('hostname') or '', (device_info or {}).get('ip_address') or '', status, safe_err, placeholder, enc_out, expiry, now, now))
            conn.commit()
        except Exception as e:
            _logger.warning(f"Failed to record instant execution: {e}")
def _create_linked_asset_for_device(conn, device_id: str, device: dict) -> str | None:
    now, asset_id = _utc_now(), f"asset-{uuid.uuid4().hex[:12]}"
    vendor = device.get('vendor') or _vendor_from_platform(device.get('platform', ''))
    enc = lambda k: encrypt_credential(v) if (v := device.get(k) or '') else ''
    try:
        with _savepoint(conn, "_nexora_dev_asset"):
            conn.execute(
                'INSERT INTO physical_assets (id, asset_type, asset_tag, serial_number, vendor, model, hostname, site_id, rack, rack_unit, u_height, planned_start_u, management_ip, business_ip, device_role, vlan, uplink_switch, uplink_port, status, lifecycle_status, purchase_date, warranty_expiry, department, notes, created_at, updated_at, platform, connection_method, device_category, function, zone, username, normal_username, normal_password, admin_username, admin_password, auth_model, enable_password, management_port) VALUES (' + ', '.join('?' * 39) + ')',
                (asset_id, 'network_device', '', device.get('sn', ''), vendor, device.get('model', ''), device.get('hostname', ''), device.get('site_id') or device.get('site', ''), '', '', 1, None, device.get('ip_address', ''), '', device.get('role', ''), '', '', '', 'active', device.get('lifecycle_status') or 'staging', '', '', '', '', now, now, device.get('platform', ''), device.get('connection_method', 'ssh'), device.get('device_category', ''), device.get('function', ''), device.get('zone', 'Unknown') or 'Unknown', device.get('username', ''), device.get('normal_username', ''), enc('normal_password'), device.get('admin_username', ''), enc('admin_password'), device.get('auth_model', 'single'), enc('enable_password'), int(device.get('management_port') or 22)),
            )
            conn.execute('UPDATE physical_assets SET ssh_algorithm_profile = ? WHERE id = ?', (normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile')), asset_id))
            conn.execute('UPDATE devices SET asset_id = ?, vendor = ? WHERE id = ?', (asset_id, vendor, device_id))
        return asset_id
    except Exception as exc:
        _logger.warning('Failed to create linked asset for device %s: %s', device_id, exc)
        return None
def _probe_tcp_port(host: str, port: int, timeout: float = 1.5) -> tuple[bool, float | None, str | None]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, round((time.perf_counter() - t0) * 1000, 1), None
    except OSError as exc:
        return False, round((time.perf_counter() - t0) * 1000, 1), str(exc)
def _build_probe_stage(stage: str, ok: bool, summary: str, detail: str, latency_ms: float | None = None) -> dict:
    return {'stage': stage, 'ok': ok, 'summary': summary, 'detail': detail, 'latency_ms': latency_ms}
def _sanitize_device_item(item: dict) -> dict:
    s = dict(item)
    if (hn := str(s.get('asset_hostname') or '').strip()): s['hostname'] = hn
    s['ssh_algorithm_profile'] = normalize_ssh_algorithm_profile(s.get('ssh_algorithm_profile'))
    for k in ('web_access_enabled', 'web_http_enabled', 'web_https_enabled'):
        if k in s: s[k] = bool(s[k])
    s['site'] = s['datacenter'] = canonical_site_name(s)
    if (csid := str(s.get('canonical_site_id') or '').strip()): s['site_id'] = csid
    if (crid := str(s.get('cmdb_rack_id') or '').strip()) and not str(s.get('rack_id') or '').strip(): s['rack_id'] = crid
    for k in ('fan_status', 'psu_status'):
        if k in s: s[k] = normalize_hardware_status(s.get(k))
    s['lifecycle_status'] = str(s.get('asset_lifecycle_status') or '').strip() or str(s.get('lifecycle_status') or '').strip() or 'staging'
    for secret in ('password', 'enable_password', 'snmp_community'):
        if secret in s: s[secret] = ''
    return s
def _automation_vendor(device_vendor: Any, platform: Any) -> str:
    if device_vendor:
        return str(device_vendor)
    raw = str(platform or '').strip()
    key = _AUTOMATION_PLATFORM_LABEL_ALIASES.get(raw.lower(), raw.lower())
    return _AUTOMATION_PLATFORM_VENDOR_MAP.get(_AUTOMATION_PLATFORM_ALIASES.get(key, key), _AUTOMATION_PLATFORM_VENDOR_MAP.get(raw, 'Other'))
def _automation_site_label(site_name: Any, site_code: Any, site_value: Any) -> str:
    return next((v for raw in (site_name, site_code, site_value) if (v := str(raw or '').strip()) and not re.fullmatch(r'site-[a-z0-9]+', v, re.IGNORECASE)), 'Unassigned')
def _device_site_filter(conn, requested_site: str) -> tuple[str, list[Any]]:
    sv = str(requested_site or '').strip()
    if not sv:
        return '', []
    if sv in _UNASSIGNED_SITE_TOKENS or re.fullmatch(r'site-[a-z0-9]+', sv, re.IGNORECASE):
        sv = 'Unassigned'
    matching_ids, unlabeled_ids = [], []
    for r in conn.execute('SELECT id, site_name, site_code FROM sites').fetchall():
        sid, sn, sc = str(r['id'] or ''), str(r['site_name'] or '').strip(), str(r['site_code'] or '').strip()
        has_lbl = any(v and not re.fullmatch(r'site-[a-z0-9]+', v, re.IGNORECASE) for v in (sn, sc))
        (matching_ids if has_lbl and _automation_site_label(sn, sc, sid) == sv else unlabeled_ids if not has_lbl else []).append(sid)
    preds, params = [], []
    if matching_ids:
        preds.append(f"{_DEVICE_SITE_EXPR} IN ({', '.join('?' for _ in matching_ids)})"); params.extend(matching_ids)
    fb = ['s.id IS NULL'] + ([f"{_DEVICE_SITE_EXPR} IN ({', '.join('?' for _ in unlabeled_ids)})"] if unlabeled_ids else [])
    if unlabeled_ids:
        params.extend(unlabeled_ids)
    if sv == 'Unassigned':
        internal = [str(r['site']) for r in conn.execute('SELECT DISTINCT site FROM devices WHERE site IS NOT NULL').fetchall() if re.fullmatch(r'site-[a-z0-9]+', str(r['site'] or '').strip(), re.IGNORECASE)]
        raw_preds = ["d.site IS NULL", "TRIM(COALESCE(d.site, '')) = ''", "TRIM(d.site) = 'Unassigned'"] + ([f"d.site IN ({', '.join('?' for _ in internal)})"] if internal else [])
        params.extend(internal); raw_pred = f"({' OR '.join(raw_preds)})"
    else:
        raw_pred = 'TRIM(d.site) = ?'; params.append(sv)
    preds.append(f"(({' OR '.join(fb)}) AND {raw_pred})")
    return f"({' OR '.join(preds)})", params
def _device_list_facets(conn, from_clause: str, where_sql: str, params: list[Any]) -> dict:
    rows = conn.execute(f"SELECT s.site_name, s.site_code, d.site, d.role, d.status, COUNT(DISTINCT d.id) AS device_count, COUNT(DISTINCT CASE WHEN d.status = 'online' THEN d.id END) AS online_count {from_clause} {where_sql} GROUP BY s.site_name, s.site_code, d.site, d.role, d.status", tuple(params)).fetchall()
    site_cnts, role_cnts = {}, {}
    for r in rows:
        sl, rl = _automation_site_label(r['site_name'], r['site_code'], r['site']), str(r['role'] or '') or 'Unassigned'
        c, oc = int(r['device_count'] or 0), int(r['online_count'] or 0)
        for target, key, base in ((site_cnts, sl, {'site': sl}), (role_cnts, (sl, rl), {'site': sl, 'role': rl})):
            e = target.setdefault(key, {**base, 'count': 0, 'online_count': 0}); e['count'] += c; e['online_count'] += oc
    vrows = conn.execute(f"SELECT d.vendor, d.platform {from_clause} {where_sql} GROUP BY d.vendor, d.platform", tuple(params)).fetchall()
    return {'sites': sorted(site_cnts.values(), key=lambda i: str(i['site']).casefold()), 'site_roles': sorted(role_cnts.values(), key=lambda i: (str(i['site']).casefold(), str(i['role']).casefold())), 'vendors': sorted({_automation_vendor(r['vendor'], r['platform']) for r in vrows})}
def _automation_vendor_filter(conn, from_clause: str, where_sql: str, params: list[Any], requested_vendor: str) -> tuple[str, list[Any]]:
    clauses, fparams = ['d.vendor = ?'], [requested_vendor]
    pwhere = f"{where_sql} AND COALESCE(d.vendor, '') = ''" if where_sql else "WHERE COALESCE(d.vendor, '') = ''"
    matching = [r['platform'] for r in conn.execute(f'SELECT DISTINCT d.platform {from_clause} {pwhere}', tuple(params)).fetchall() if _automation_vendor('', r['platform']) == requested_vendor]
    vals, pclauses = [v for v in matching if v is not None], []
    if vals:
        pclauses.append(f"d.platform IN ({', '.join('?' for _ in vals)})"); fparams.extend(vals)
    if any(v is None for v in matching):
        pclauses.append('d.platform IS NULL')
    if pclauses:
        clauses.append(f"(COALESCE(d.vendor, '') = '' AND ({' OR '.join(pclauses)}))")
    return f"({' OR '.join(clauses)})", fparams
def _resolve_device_site_id(conn, site_id: str | None, site_name: str | None) -> str:
    if (rid := str(site_id or '').strip()) and (r := conn.execute('SELECT id FROM sites WHERE id = ?', (rid,)).fetchone()):
        return str(r['id'])
    if (rn := str(site_name or '').strip()) and (r := conn.execute('SELECT id FROM sites WHERE LOWER(site_name) = LOWER(?) OR LOWER(site_code) = LOWER(?) LIMIT 1', (rn, rn)).fetchone()):
        return str(r['id'])
    return ''
def _clean_ssh_error_text(error_text: str) -> str:
    s, prefix = (error_text or '').strip(), "A paramiko SSHException occurred during connection creation:"
    return s[len(prefix):].strip() if s.startswith(prefix) else s
def _build_ssh_failure_response(hostname: str | None, ip_address: str, error_text: str, probe_output: list[str], probe_stages: list[dict], status_code: int = 400, port: int = 22) -> JSONResponse:
    friendly = _clean_ssh_error_text(error_text)
    friendly = next((msg for tok, msg in (("Error reading SSH protocol banner", "读取 SSH 协议 Banner 失败 (Error reading SSH protocol banner)"), ("Authentication failed", "身份验证失败 (Authentication failed)"), ("Connection refused", "连接被拒绝 (Connection refused)"), ("Connection timed out", "连接超时 (Connection timed out)")) if tok in friendly), friendly)
    err_code = get_ssh_error_code(error_text)
    stage_msgs = {
        'legacy_ssh_algorithms': ('设备 SSH 算法较旧，兼容重试后仍未完成协商。', 'SSH 协商失败，目标设备仅接受较旧的算法组合。'),
        'ssh_authentication_failed': ('设备可达，但 SSH 认证被拒绝。请核对账号密码或 AAA/VTY 配置。', f'TCP/{port} 已通，认证请求已到达设备，但用户名或密码被拒绝。'),
        'ssh_transport_timeout': ('设备管理口可达，但 SSH 会话建立或读取超时。', '传输层连接建立后响应超时，通常与设备负载或中间策略有关。'),
        'ssh_transport_unreachable': ('设备 IP 可达，但 SSH 传输层未正常建立。', f'目标主机未完成 SSH 会话建立，请检查 {port} 端口、SSH 服务或安全策略。'),
        'ssh_host_key_untrusted': ('设备可达，但 SSH 主机密钥未登记或与已登记指纹不一致。', '请管理员核对设备 SHA256 主机密钥指纹后，再在资产 PAM Host Key 设置中登记。'),
    }
    detail, stage_detail = stage_msgs.get(err_code, (f"SSH login failed for {hostname or ip_address}: {friendly}", friendly))
    content: dict[str, Any] = {'detail': detail, 'raw_error': friendly, 'output': "\n".join(probe_output + [f"SSH login: failed ({friendly})"]), 'check_mode': 'deep', 'stages': probe_stages + [_build_probe_stage('ssh', False, 'SSH login failed', stage_detail)]}
    if err_code:
        content.update({'error_code': err_code, 'guidance': build_ssh_error_guidance(error_text)})
    return JSONResponse(status_code=status_code, content=content)
def _build_device_operation_ssh_failure_response(device_info: dict, error_text: str, operation: str) -> JSONResponse | None:
    if not (err_code := get_ssh_error_code(error_text)):
        return None
    hn, ip = device_info.get('hostname') or device_info.get('name') or '', device_info.get('ip_address') or device_info.get('management_ip') or ''
    lbl, friendly = hn or ip or 'device', _clean_ssh_error_text(error_text)
    return JSONResponse(status_code=400, content={'detail': _SSH_OP_ERR_MSGS[err_code].format(lbl=lbl) if err_code in _SSH_OP_ERR_MSGS else f'{operation} failed: {friendly}', 'error_code': err_code, 'guidance': build_ssh_error_guidance(error_text), 'raw_error': friendly, 'operation': operation, 'device': {'id': device_info.get('id') or '', 'hostname': hn, 'ip_address': ip}})
def _resolve_payload_password(value) -> str:
    return '' if value in (None, '') else ((decrypt_credential(pwd) or '') if (pwd := str(value)).startswith(('enc:v1:', 'enc:v2:')) else pwd)
def _resolve_connection_target(payload: dict, *, user=None) -> dict:
    resolved = {k: payload.get(k) for k in ('hostname', 'ip_address', 'username', 'password', 'ssh_algorithm_profile')}
    resolved.update({'method': payload.get('method', 'ssh'), 'platform': payload.get('platform', 'cisco_ios'), 'check_mode': str(payload.get('check_mode') or 'quick').lower(), 'port': payload.get('port') or payload.get('management_port')})
    if not (did := payload.get('device_id')):
        resolved['password'] = _resolve_payload_password(resolved.get('password')); return resolved
    with _db() as conn:
        row = conn.execute(
            "SELECT d.*, pa.hostname AS asset_hostname, "
            "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS resolved_site_id, "
            "COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id "
            "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
            "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
            (did,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Device not found')
        stored = dict(row)
        _enforce_device_row_scope(conn, user, stored, 'update')
    creds = resolve_device_credentials(stored)
    resolved.update({
        'hostname': stored.get('asset_hostname') or resolved['hostname'] or stored.get('hostname'),
        'ip_address': resolved['ip_address'] or stored.get('ip_address'),
        'username': resolved['username'] or creds['username'] or '',
        'method': payload.get('method') or stored.get('connection_method') or 'ssh',
        'platform': payload.get('platform') or stored.get('platform') or 'cisco_ios',
        'ssh_algorithm_profile': payload.get('ssh_algorithm_profile') or stored.get('ssh_algorithm_profile'),
        'password': _resolve_payload_password(payload.get('password')) or creds['password'],
        'enable_password': creds['enable_password'],
        'priv_username': creds.get('priv_username', '') or stored.get('priv_username') or '',
        'port': resolved.get('port') or stored.get('management_port') or stored.get('port'),
    })
    return resolved
def _fetch_interface_data_by_device_ids(conn, device_ids: list[str]) -> dict[str, list[dict]]:
    unique_ids = list(dict.fromkeys(str(d) for d in device_ids if d))
    if not unique_ids:
        return {}
    ph = ','.join('?' for _ in unique_ids)
    try:
        with _savepoint(conn, "_nexora_dev_intfs"):
            rows = conn.execute(
                f"WITH latest_telemetry AS (SELECT DISTINCT ON (device_id, interface_name) device_id, interface_name, status, speed_mbps, in_bps, out_bps, bw_in_pct, bw_out_pct, in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards, fcs_errors, frame_too_long_errors, mac_rx_errors, symbol_errors, packet_counter_source, fcs_source FROM interface_telemetry_raw WHERE device_id IN ({ph}) ORDER BY device_id, interface_name, ts DESC) "
                f"SELECT i.device_id, i.interface_name as name, i.description, COALESCE(t.status, i.oper_status) as status, COALESCE(t.speed_mbps, i.speed / 1000000.0) as speed_mbps, COALESCE(t.in_bps, 0.0) as in_bps, COALESCE(t.out_bps, 0.0) as out_bps, COALESCE(t.bw_in_pct, 0.0) as bw_in_pct, COALESCE(t.bw_out_pct, 0.0) as bw_out_pct, COALESCE(t.in_pkts, 0) as in_packets_total, COALESCE(t.out_pkts, 0) as out_packets_total, COALESCE(t.in_pkts, 0) as in_ucast_pkts, COALESCE(t.out_pkts, 0) as out_ucast_pkts, COALESCE(t.in_errors, 0) as in_errors, COALESCE(t.out_errors, 0) as out_errors, COALESCE(t.in_discards, 0) as in_discards, COALESCE(t.out_discards, 0) as out_discards, COALESCE(t.fcs_errors, 0) as fcs_errors, COALESCE(t.frame_too_long_errors, 0) as frame_too_long_errors, COALESCE(t.mac_rx_errors, 0) as mac_rx_errors, COALESCE(t.symbol_errors, 0) as symbol_errors, COALESCE(t.packet_counter_source, '') as packet_counter_source, COALESCE(t.fcs_source, '') as fcs_source FROM interfaces i LEFT JOIN latest_telemetry t ON i.device_id = t.device_id AND i.interface_name = t.interface_name WHERE i.device_id IN ({ph}) ORDER BY i.device_id, i.interface_name",
                tuple(unique_ids) * 2,
            ).fetchall()
    except Exception as exc:
        _logger.warning("Failed to fetch interfaces for device batch: %s", exc)
        return {}
    result: dict[str, list[dict]] = {did: [] for did in unique_ids}
    cfields = ('in_packets_total', 'out_packets_total', 'in_ucast_pkts', 'out_ucast_pkts', 'fcs_errors', 'frame_too_long_errors', 'mac_rx_errors', 'symbol_errors')
    for row in rows:
        rd, invalid = dict(row), []
        for f in cfields:
            if rd.get(f) is not None:
                rd[f] = serialize_counter_value(rd[f])
                if rd[f] is None: invalid.append(f)
        if invalid:
            rd['counter_quality'], rd['counter_quality_reason'] = 'invalid', 'counter value is not exactly representable: ' + ', '.join(invalid)
        result.setdefault(str(rd.pop('device_id')), []).append(rd)
    is_virt = lambda n: not (lo := str(n or '').strip().casefold()) or lo.startswith(('lo', 'loopback', 'inloopback', 'vl', 'vlan', 'tu', 'tunnel')) or any(t in lo for t in ('tunnel', 'null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0', 'bridge-aggregation', 'route-aggregation', 'eth-trunk', 'port-channel', 'portchannel', 'lag'))
    for items in result.values():
        phys = [i for i in items if not is_virt(i.get('name'))]
        sigs = {tuple(int(i.get(k) or 0) for k in ('in_errors', 'out_errors', 'in_discards', 'out_discards')) for i in phys}
        if len(phys) >= 3 and len(sigs) == 1 and any(sig := next(iter(sigs))):
            reason = f'SNMP returned the same non-zero error/discard tuple for {len(phys)} physical interfaces (IN errors={sig[0]}, OUT errors={sig[1]}, IN discards={sig[2]}, OUT discards={sig[3]}); raw values are preserved but should be checked against the device SNMP view.'
            for i in phys:
                i['counter_quality'], i['counter_quality_reason'] = 'suspicious_uniform', reason
    return result
def _normalize_device_row(row, conn=None, interface_data=None):
    item = dict(row)
    item['ssh_algorithm_profile'] = normalize_ssh_algorithm_profile(item.get('ssh_algorithm_profile'))
    from core.platform_utils import normalize_device_platform
    item['platform'] = normalize_device_platform(item.get('vendor'), item.get('platform'))
    for hist in ('config_history', 'cpu_history', 'memory_history'):
        try:
            item[hist] = json.loads(item.get(hist, '[]'))
        except Exception:
            item[hist] = []
    if interface_data is not None:
        item['interface_data'] = interface_data
    else:
        opened = conn is None
        c = get_db_connection() if opened else conn
        try:
            item['interface_data'] = _fetch_interface_data_by_device_ids(c, [str(item['id'])]).get(str(item['id']), [])
        except Exception as exc:
            _logger.warning("Failed to fetch interfaces for device %s: %s", item.get('id'), exc); item['interface_data'] = []
        finally:
            if opened: c.close()
    return _sanitize_device_item(item)
def _annotate_devices_with_tags(conn, items: list) -> list:
    if not (dids := [d['id'] for d in items if d.get('id')]):
        return items
    tag_map: dict[str, list] = {}
    for r in conn.execute(f"SELECT dt.resource_id AS device_id, td.id, td.category, td.code, td.label, td.label_zh, td.color, td.icon, td.description, td.sort_order, td.built_in, td.source_type, td.is_system, td.is_active FROM tag_assignments dt JOIN tag_definitions td ON dt.tag_id = td.id WHERE dt.resource_type='device' AND dt.resource_id IN ({','.join('?' * len(dids))}) ORDER BY td.category, td.sort_order, td.code", tuple(dids)).fetchall():
        tag_map.setdefault(r['device_id'], []).append({**{k: r[k] for k in ('id', 'category', 'code', 'label', 'label_zh', 'color', 'icon', 'description', 'sort_order', 'built_in')}, 'value': r['code']})
    for item in items:
        item['tags'] = tag_map.get(item['id'], []); item['tag_ids'] = [t['id'] for t in item['tags']]
    return items
def _annotate_devices_with_platform_binding(conn, items: list) -> list:
    if not items:
        return items
    pids = list(dict.fromkeys(str(i.get('platform_profile_id') or '').strip() for i in items if str(i.get('platform_profile_id') or '').strip()))
    pmap: dict[str, dict[str, Any]] = {}
    if pids:
        try:
            with _savepoint(conn, "_nexora_dev_platbind"):
                for r in conn.execute(f"SELECT id, platform_code, name_zh, name_en, vendor, parser_platform, source, status FROM platform_profiles WHERE id IN ({','.join('?' for _ in pids)})", tuple(pids)).fetchall():
                    p, meta = dict(r), PLATFORM_CATALOG_METADATA.get(str(r['platform_code'] or '').strip().lower()) or {}
                    pmap[str(p.get('id') or '')] = {**{k: p.get(k) for k in ('id', 'platform_code', 'name_zh', 'name_en', 'vendor', 'parser_platform', 'source')}, 'adaptation_version': meta.get('version', 'common')}
        except Exception as exc:
            _logger.warning('Failed to annotate platform binding metadata: %s', exc)
    for item in items:
        item['platform_binding'] = pmap.get(pid) if (pid := str(item.get('platform_profile_id') or '').strip()) else None
    return items
def _apply_asset_view_scope(conn, user, clauses: list[str], params: list[Any]):
    if not isinstance(user, dict):
        return None
    scope = allowed_resource_scope(conn, user, 'asset', 'view')
    scope_sql, scope_params = device_scope_predicate(scope, device_alias='d')
    if scope_sql:
        clauses.append(scope_sql); params.extend(scope_params)
    if scope.tenant_id:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?"); params.append(scope.tenant_id)
    return scope
_DEVICE_ASSET_COLS = (
    ", pa.asset_tag, pa.serial_number AS asset_serial_number, pa.hostname AS asset_hostname, pa.vendor AS asset_vendor, "
    "pa.model AS asset_model, pa.asset_type, pa.management_ip AS asset_management_ip, pa.business_ip AS asset_business_ip, "
    "pa.business_ip, pa.site_id AS asset_site_id, pa.rack, pa.rack_unit, pa.department, pa.warranty_expiry, pa.purchase_date, "
    "pa.vlan, pa.uplink_switch, pa.uplink_port, pa.lifecycle_status AS asset_lifecycle_status, pa.status AS asset_status, "
    "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS canonical_site_id, s.site_name, s.site_code, "
    "s.country AS site_country, s.state_province AS site_state_province, s.city AS site_city, s.district AS site_district, "
    "COALESCE(NULLIF(r.id, ''), NULLIF(r_legacy.id, ''), '') AS cmdb_rack_id, COALESCE(NULLIF(r.rack_code, ''), NULLIF(r_legacy.rack_code, ''), '') AS rack_code, "
    "COALESCE(NULLIF(TRIM(r.name), ''), NULLIF(TRIM(r_legacy.name), ''), NULLIF(TRIM(r.rack_name), ''), NULLIF(TRIM(r_legacy.rack_name), ''), '') AS rack_name, "
    "COALESCE(NULLIF(r.datacenter, ''), NULLIF(r_legacy.datacenter, ''), '') AS rack_datacenter, COALESCE(NULLIF(r.floor, ''), NULLIF(r_legacy.floor, ''), '') AS rack_floor, "
    "COALESCE(NULLIF(r.room, ''), NULLIF(r_legacy.room, ''), '') AS rack_room, COALESCE(NULLIF(r.row, ''), NULLIF(r_legacy.row, ''), '') AS rack_row, "
    "COALESCE(awp.has_web, FALSE) AS web_access_enabled, COALESCE(awp.has_http, FALSE) AS web_http_enabled, "
    "COALESCE(awp.has_https, FALSE) AS web_https_enabled, COALESCE(pa.winrm_enabled, FALSE) AS winrm_enabled"
)
_DEVICE_FROM_CLAUSE = (
    "FROM devices d LEFT JOIN physical_assets pa ON d.asset_id = pa.id "
    "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) "
    "LEFT JOIN (SELECT asset_id, TRUE AS has_web, BOOL_OR(LOWER(scheme) = 'http') AS has_http, BOOL_OR(LOWER(scheme) = 'https') AS has_https FROM asset_web_access_profiles WHERE enabled = 1 GROUP BY asset_id) awp ON awp.asset_id = pa.id "
    "LEFT JOIN rack_devices rd ON rd.id = (SELECT MIN(rd_pick.id) FROM rack_devices rd_pick WHERE rd_pick.asset_id = pa.id AND COALESCE(NULLIF(TRIM(rd_pick.stack_member_id), ''), '') = '' HAVING COUNT(*) = 1) "
    "LEFT JOIN racks r ON r.id = COALESCE(NULLIF(d.rack_id, ''), NULLIF(rd.rack_id, '')) "
    "LEFT JOIN racks r_legacy ON r_legacy.id = (SELECT MIN(legacy_rack.id) FROM racks legacy_rack WHERE NULLIF(pa.rack, '') IS NOT NULL AND legacy_rack.site_id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AND (legacy_rack.rack_code = pa.rack OR legacy_rack.rack_name = pa.rack OR legacy_rack.name = pa.rack) HAVING COUNT(*) = 1)"
)
_DEVICE_LIGHT_COLS = (
    "d.id, d.hostname, d.ip_address, d.platform, d.status, d.compliance, d.sn, d.model, d.version, d.role, d.site, d.uptime, "
    "d.connection_method, d.cpu_usage, d.memory_usage, d.temp, d.site_id, d.fan_status, d.psu_status, d.sys_name, "
    "d.sys_location, d.sys_contact, d.asset_id, d.vendor, d.device_category, d.management_port, d.lifecycle_status, "
    "d.ssh_algorithm_profile, d.platform_profile_id, d.platform_source, d.platform_locked"
)
_DEVICE_SORTABLE = {'hostname': "COALESCE(NULLIF(pa.hostname, ''), d.hostname)", 'model': 'd.model', 'platform': 'd.platform', 'site': "COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), d.site)", 'connection_method': 'd.connection_method', 'status': 'd.status', 'offline_first': "CASE LOWER(COALESCE(d.status, '')) WHEN 'offline' THEN 0 WHEN 'warning' THEN 1 WHEN 'unknown' THEN 2 WHEN 'pending' THEN 3 WHEN 'online' THEN 4 ELSE 5 END", 'ip_address': 'd.ip_address', 'role': 'd.role'}
_INVENTORY_LIFECYCLE = "COALESCE(NULLIF(BTRIM(pa.lifecycle_status), ''), NULLIF(BTRIM(d.lifecycle_status), ''), 'staging')"
_INVENTORY_HEALTH = "(SELECT health_status FROM device_health_samples WHERE device_id = d.id ORDER BY ts DESC LIMIT 1)"
_INVENTORY_ALERT = "EXISTS (SELECT 1 FROM alert_events ae WHERE ae.device_id = d.id AND ae.resolved_at IS NULL AND COALESCE(ae.workflow_status, 'open') <> 'suppressed')"
_INVENTORY_QUICK = {
    'offline': "d.status = 'offline'",
    'staging_maintenance': f"({_INVENTORY_LIFECYCLE} IN ('staging','maintenance') OR d.status = 'pending')",
    'healthy': f"(d.status = 'online' AND {_INVENTORY_HEALTH} = 'healthy' AND NOT {_INVENTORY_ALERT})",
    'warning': f"({_INVENTORY_HEALTH} IN ('warning','critical') OR {_INVENTORY_ALERT})",
}


@router.get("/devices")
def read_devices(
    search: Optional[str] = Query(default=None), platform: Optional[str] = Query(default=None),
    role: Optional[str] = Query(default=None), role_exact: bool = Query(default=False),
    status: Optional[str] = Query(default=None), site: Optional[str] = Query(default=None),
    site_id: str = 'all', vendor: Optional[str] = Query(default=None),
    device_category: Optional[str] = Query(default=None, pattern='^(network|server)$'),
    mode: Optional[str] = Query(default='full'), sort_key: Optional[str] = Query(default=None),
    sort_direction: Optional[str] = Query(default='asc'), page: Optional[int] = Query(default=None, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=1000), include_facets: bool = Query(default=False),
    asset_type: Optional[str] = Query(default='all'), user=require_role("Viewer"),
    lifecycle_status: str = 'all', tag_ids: str = '', quick_filter: str = 'all', include_counts: bool = True,
):
    with _db() as conn:
        base_clauses, base_params = [], []
        _apply_asset_view_scope(conn, user, base_clauses, base_params)
        req_sid = str(site_id or 'all').strip() or 'all'
        if req_sid.lower() != 'all':
            if not isinstance(user, dict):
                raise HTTPException(status_code=403, detail='Site scope requires an authenticated user')
            enforce_device_site_scope(conn, user, req_sid, action='view', resource_type='asset')
            base_clauses.append(f"{_DEVICE_SITE_EXPR} = ?"); base_params.append(req_sid)
        if asset_type and asset_type != 'all':
            base_clauses.append(f"{_ASSET_TYPE_EXPR} = ?"); base_params.append(asset_type)
        if search and search.strip():
            base_clauses.append("(COALESCE(NULLIF(pa.hostname, ''), d.hostname) ILIKE ? OR d.ip_address ILIKE ? OR d.sn ILIKE ? OR pa.asset_tag ILIKE ? OR pa.management_ip ILIKE ? OR pa.business_ip ILIKE ? OR pa.site_id ILIKE ? OR pa.vendor ILIKE ? OR pa.model ILIKE ?)"); base_params.extend([f"%{search.strip()}%"] * 9)
        if quick_filter != 'all' and quick_filter not in _INVENTORY_QUICK:
            raise HTTPException(status_code=422, detail='Invalid inventory filter')
        if lifecycle_status and lifecycle_status != 'all':
            base_clauses.append(f"{_INVENTORY_LIFECYCLE} = ?")
            base_params.append(lifecycle_status)
        tags = [tag.strip() for tag in tag_ids.split(',') if tag.strip()]
        if tags:
            base_clauses.append("EXISTS (SELECT 1 FROM tag_assignments ta WHERE ta.resource_type='device' AND ta.resource_id=d.id AND ta.tag_id=ANY(?))")
            base_params.append(tags)
        clauses, params = list(base_clauses), list(base_params)
        if platform and platform != 'all':
            clauses.append('d.platform = ?'); params.append(platform)
        if role and role != 'all':
            if role.strip().lower() in {'unassigned', '未分配', '__unassigned__'}:
                clauses.append("TRIM(COALESCE(d.role, '')) = ''")
            elif role_exact:
                clauses.append("LOWER(TRIM(COALESCE(d.role, ''))) = ?"); params.append(role.strip().lower())
            else:
                clauses.append('LOWER(d.role) LIKE ?'); params.append(f'%{role.lower()}%')
        status_sql, status_params = ("COALESCE(d.status, '') <> 'online'", []) if status == 'not_online' else (('d.status = ?', [status]) if status and status != 'all' else ('', []))
        if site and site.strip() and site != 'all' and (scf := _device_site_filter(conn, site))[0]:
            clauses.append(scf[0]); params.extend(scf[1])
        if device_category:
            kws = ('linux', 'ubuntu', 'centos', 'windows', 'debian', 'redhat', 'esxi', 'docker', 'alma', 'rocky', 'oracle', 'server', 'service')
            spred = '(' + ' OR '.join("LOWER(COALESCE(d.platform, '')) LIKE ? OR LOWER(COALESCE(d.role, '')) LIKE ?" for _ in kws) + ')'
            clauses.append(spred if device_category == 'server' else f'NOT {spred}'); params.extend([f'%{k}%' for k in kws for _ in range(2)])
        mk_where = lambda cs: f"WHERE {' AND '.join(cs)}" if cs else ''
        if vendor and vendor != 'all':
            vc, vp = _automation_vendor_filter(conn, _DEVICE_FROM_CLAUSE, mk_where(clauses), params, vendor)
            clauses.append(vc); params.extend(vp)
        sc_where, sc_params = mk_where(clauses), list(params)
        if status_sql:
            clauses.append(status_sql); params.extend(status_params)
        where_sql, facet_clauses, facet_params = mk_where(clauses), list(base_clauses), list(base_params)
        if status_sql:
            facet_clauses.append(status_sql); facet_params.extend(status_params)
        order_col, order_dir = _DEVICE_SORTABLE.get(sort_key or '', "COALESCE(NULLIF(pa.hostname, ''), d.hostname)"), ('DESC' if str(sort_direction).lower() == 'desc' else 'ASC')
        mode_name = str(mode or 'full').lower()
        select_clause = f"{_DEVICE_LIGHT_COLS}{_DEVICE_ASSET_COLS}" if mode_name in {'light', 'topology'} else f'd.*{_DEVICE_ASSET_COLS}'
        def _shape_rows(rows, strip_total=False):
            idata = {} if mode_name == 'light' else _fetch_interface_data_by_device_ids(conn, [str(d['id']) for d in rows])
            out = []
            for d in rows:
                it = _sanitize_device_item(dict(d)) if mode_name == 'light' else _normalize_device_row(d, conn, idata.get(str(d['id']), []))
                if strip_total: it.pop('_total_count', None)
                out.append(it)
            return annotate_devices_with_health(conn, _annotate_devices_with_tags(conn, _annotate_devices_with_platform_binding(conn, out)))
        counts_where = where_sql
        if quick_filter != 'all':
            where_sql = mk_where([*clauses, _INVENTORY_QUICK[quick_filter]])
        if page is None or page_size is None:
            return _shape_rows(conn.execute(f'SELECT {select_clause} {_DEVICE_FROM_CLAUSE} {where_sql} ORDER BY {order_col} {order_dir}, d.id ASC LIMIT 200', tuple(params)).fetchall())
        status_counts = {r['status']: r['cnt'] for r in conn.execute(f'SELECT d.status, COUNT(DISTINCT d.id) AS cnt {_DEVICE_FROM_CLAUSE} {sc_where} GROUP BY d.status', tuple(sc_params)).fetchall()} if include_counts else {}
        health_counts = None
        if include_counts and asset_type == 'network_device':
            hrow = conn.execute(
                f"SELECT COUNT(*) AS all_count, COUNT(*) FILTER (WHERE d.status='offline') AS offline, "
                f"COUNT(*) FILTER (WHERE {_INVENTORY_QUICK['healthy']}) AS healthy, "
                f"COUNT(*) FILTER (WHERE {_INVENTORY_QUICK['warning']}) AS warning, "
                f"COUNT(*) FILTER (WHERE {_INVENTORY_QUICK['staging_maintenance']}) AS staging_maintenance "
                f"{_DEVICE_FROM_CLAUSE} {counts_where}",
                tuple(params),
            ).fetchone()
            health_counts = {k: int(hrow[k] or 0) for k in ('healthy', 'warning', 'staging_maintenance', 'all_count', 'offline')}
        offset = (page - 1) * page_size
        devices = conn.execute(f'SELECT {select_clause}, COUNT(*) OVER() AS _total_count {_DEVICE_FROM_CLAUSE} {where_sql} ORDER BY {order_col} {order_dir}, d.id ASC LIMIT ? OFFSET ?', tuple([*params, page_size, offset])).fetchall()
        total = int(devices[0]['_total_count'] or 0) if devices else (int((conn.execute(f'SELECT COUNT(*) AS count {_DEVICE_FROM_CLAUSE} {where_sql}', tuple(params)).fetchone() or {'count': 0})['count']) if offset > 0 else 0)
        resp: dict[str, Any] = {'items': _shape_rows(devices, strip_total=True), 'total': total, 'page': page, 'page_size': page_size, 'status_counts': status_counts}
        if health_counts is not None: resp['health_counts'] = health_counts
        if include_facets: resp['facets'] = _device_list_facets(conn, _DEVICE_FROM_CLAUSE, mk_where(facet_clauses), facet_params)
        return resp
@router.get("/devices/summary")
def read_devices_summary(asset_type: Optional[str] = Query(default='network_device'), site_id: str = 'all', user=require_role("Viewer")):
    with _db() as conn:
        clauses, params = ([f"{_ASSET_TYPE_EXPR} = ?"], [asset_type]) if asset_type and asset_type != 'all' else ([], [])
        scope = _apply_asset_view_scope(conn, user, clauses, params)
        base_from = f"FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = {_DEVICE_SITE_EXPR}"
        site_rows = conn.execute(f"SELECT {_DEVICE_SITE_EXPR} AS site_id, COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), NULLIF(d.site, '')) AS site_name, COUNT(DISTINCT d.id) AS device_count {base_from} {'WHERE ' + ' AND '.join(clauses) if clauses else ''} GROUP BY 1, 2 HAVING {_DEVICE_SITE_EXPR} IS NOT NULL ORDER BY 2", tuple(params)).fetchall()
        site_options = [{'site_id': str(r['site_id'] or ''), 'site_name': str(r['site_name'] or r['site_id'] or ''), 'device_count': int(r['device_count'] or 0)} for r in site_rows if str(r['site_id'] or '').strip()]
        site_counts = {o['site_id']: o['device_count'] for o in site_options}
        if isinstance(user, dict) and scope is not None and scope.device_group_ids is None:
            sc_where, sc_params = [], []
            if scope.site_ids is not None:
                sc_where.append(f"s.id IN ({','.join('?' for _ in scope.site_ids)})" if scope.site_ids else '1 = 0'); sc_params.extend(scope.site_ids)
            if scope.tenant_id:
                sc_where.append('s.tenant_id = ?'); sc_params.append(scope.tenant_id)
            site_options = [{'site_id': str(r['site_id'] or ''), 'site_name': str(r['site_name'] or r['site_id'] or ''), 'device_count': site_counts.get(str(r['site_id'] or ''), 0)} for r in conn.execute(f"SELECT s.id AS site_id, COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), s.id) AS site_name FROM sites s {'WHERE ' + ' AND '.join(sc_where) if sc_where else ''} ORDER BY 2", tuple(sc_params)).fetchall()]
        req_sid = str(site_id or 'all').strip() or 'all'
        if req_sid.lower() != 'all':
            if not (enforce_device_site_scope(conn, user, req_sid, action='view', resource_type='asset') if isinstance(user, dict) else {'id': req_sid}):
                raise HTTPException(status_code=404, detail='Site not found')
            if not any(o['site_id'] == req_sid for o in site_options):
                raise HTTPException(status_code=403, detail='Site is outside the visible device scope')
            clauses.append(f"{_DEVICE_SITE_EXPR} = ?"); params.append(req_sid)
        pexpr, sexpr = "COALESCE(NULLIF(TRIM(d.platform), ''), 'unknown')", "LOWER(TRIM(COALESCE(d.status, '')))"
        rows = conn.execute(f"SELECT {pexpr} AS platform, COUNT(DISTINCT d.id) AS platform_count, COUNT(DISTINCT CASE WHEN {sexpr} = 'online' THEN d.id END) AS online_count, COUNT(DISTINCT CASE WHEN {sexpr} = 'offline' THEN d.id END) AS offline_count, COUNT(DISTINCT CASE WHEN {sexpr} = 'pending' THEN d.id END) AS pending_count, COUNT(DISTINCT CASE WHEN {sexpr} NOT IN ('online', 'offline', 'pending') THEN d.id END) AS unknown_count {base_from} {'WHERE ' + ' AND '.join(clauses) if clauses else ''} GROUP BY {pexpr} ORDER BY {pexpr}", tuple(params)).fetchall()
        summary: dict[str, Any] = {'total': 0, 'online': 0, 'offline': 0, 'pending': 0, 'unknown': 0, 'by_platform': []}
        for r in rows:
            for sk, rk in (('total', 'platform_count'), ('online', 'online_count'), ('offline', 'offline_count'), ('pending', 'pending_count'), ('unknown', 'unknown_count')):
                summary[sk] += int(r[rk] or 0)
            summary['by_platform'].append({'platform': str(r['platform'] or 'unknown'), 'count': int(r['platform_count'] or 0)})
        summary.update({'sites': site_options, 'scope': {'site_id': req_sid, 'kind': 'site' if req_sid.lower() != 'all' else 'all_authorized_sites'}, 'as_of': datetime.now(timezone.utc).replace(microsecond=0).isoformat()})
        return summary
# SNMP MIB Repository
def _ensure_builtin_mibs_seeded(conn) -> None:
    row = conn.execute("SELECT COUNT(*) AS c FROM snmp_mibs").fetchone()
    if not row or int(row[0] if isinstance(row, tuple) else row["c"]) == 0:
        seed_builtin_mibs()
@router.get("/platform-registry/mibs")
def get_snmp_mibs(search: str = Query("", max_length=128), vendor: str = Query("", max_length=64), page: int = Query(1, ge=1, le=100000), page_size: int = Query(40, ge=10, le=100), status: str = Query("", max_length=32), user=require_role("Viewer")):
    with _db() as conn:
        _ensure_builtin_mibs_seeded(conn)
        allowed = [*_librenms_mib_sync_vendors(list_platform_vendor_names(conn)), "Standard"]
        mibs, total = list_mibs_page(conn, search=search, vendor=vendor, page=page, page_size=page_size, status=status, allowed_vendors=allowed)
        return {"success": True, "data": mibs, "total": total, "page": page, "page_size": page_size, "stats": get_mib_repository_stats(conn, search=search, vendor=vendor, status=status, allowed_vendors=allowed)}
@router.get("/platform-registry/mibs/nodes/search")
def search_snmp_mib_nodes(query: str = Query(..., min_length=1, max_length=128), vendor: str = Query("", max_length=64), mib_id: str = Query("", max_length=64), limit: int = Query(50, ge=1, le=200), scope: str = Query("all", max_length=16), user=require_role("Viewer")):
    with _db() as conn:
        _ensure_builtin_mibs_seeded(conn)
        nodes = search_mib_nodes(conn, query=query, vendor=vendor, mib_id=mib_id, limit=limit, scope=scope, allowed_vendors=[*ASSET_NETWORK_VENDORS, *ASSET_SECURITY_VENDORS, 'Standard'])
        return {"success": True, "data": nodes, "total": len(nodes)}
@router.get("/platform-registry/mibs/nodes")
def list_snmp_mib_nodes(q: str = Query("", max_length=128), category: Literal["public", "private"] = Query("public"), vendor: str = Query("", max_length=64), page: int = Query(1, ge=1, le=100000), page_size: int = Query(20, ge=10, le=100), user=require_role("Viewer")):
    with _db() as conn:
        _ensure_builtin_mibs_seeded(conn)
        search, allowed = (q or "").strip(), ([*ASSET_NETWORK_VENDORS, *ASSET_SECURITY_VENDORS] if category == "private" else None)
        sps, sp = max(10, min(100, int(page_size))), max(1, int(page))
        return {"success": True, "data": search_mib_nodes(conn, query=search, vendor=vendor, limit=sps, offset=(sp - 1) * sps, category=category, allowed_vendors=allowed), "total": count_mib_nodes(conn, query=search, vendor=vendor, category=category, allowed_vendors=allowed), "page": sp, "page_size": sps, "category": category, "vendor": vendor, "vendors": list_mib_node_vendors(conn, category=category, allowed_vendors=allowed), "query": search}
@router.post("/platform-registry/mibs/sync-librenms")
async def trigger_sync_librenms_mibs(background_tasks: BackgroundTasks, vendors: str = Query("", description="Comma-separated registered platform vendors; empty selects all platform vendors and standard MIBs"), user=require_role("Operator")):
    global _librenms_sync_state
    if _librenms_sync_state["running"]:
        return {"success": True, "message": "LibreNMS MIB synchronization is already running", "state": _librenms_sync_state}
    if not (platform_vendors := _librenms_mib_sync_vendors(list_platform_vendor_names())):
        raise HTTPException(status_code=409, detail="No platform vendors are registered for LibreNMS MIB synchronization")
    vmap, req = _platform_mib_vendor_map(platform_vendors), [v.strip() for v in vendors.split(",") if v.strip()]
    if req:
        if any(_mib_vendor_token(v) not in vmap for v in req):
            raise HTTPException(status_code=400, detail="LibreNMS MIB sync only accepts vendors registered in the platform")
        scoped, retire = list(dict.fromkeys(vmap[_mib_vendor_token(v)] for v in req)), False
    else:
        scoped, retire = list(platform_vendors), True
    if "standard" not in {_mib_vendor_token(v) for v in scoped}:
        scoped.append("Standard")
    def _sync_worker(target_vendors_list: list[str], retire_unlisted: bool):
        _librenms_sync_state.update({"running": True, "progress": "Parsing bundled MIB definitions into the local catalog...", "started_at": time.time()})
        try:
            res = import_mibs_from_directory(mibs_dir=MIBS_DIR, target_vendors=target_vendors_list, retire_out_of_scope=retire_unlisted, retire_missing_files=False)
            res["platform_vendor_scope"] = target_vendors_list
            rres = sync_rules_from_repository(LIBRENMS_BUNDLE_DIR); res["librenms_rules"] = rres
            _librenms_sync_state.update({"last_result": res, "run_id": res.get("run_id"), "progress": f"Finished: {res.get('imported', 0)} MIBs imported, {res.get('nodes', 0)} OID nodes, {rres.get('imported', 0)} LibreNMS OS rules"})
        except Exception as exc:
            logger.error("LibreNMS MIB sync worker failed: %s", exc)
            _librenms_sync_state.update({"progress": f"Error: {exc}", "last_result": {"success": False, "error": str(exc)}})
        finally:
            _librenms_sync_state["running"] = False
    background_tasks.add_task(_sync_worker, scoped, retire)
    return {"success": True, "message": "Project-local LibreNMS MIB indexing started for registered platform vendors", "vendor_scope": scoped, "state": _librenms_sync_state}
@router.get("/platform-registry/mibs/sync-librenms/status")
def get_sync_librenms_mibs_status(user=require_role("Viewer")):
    with _db() as conn:
        rc = conn.execute("SELECT COUNT(*) AS count FROM snmp_librenms_rules").fetchone()
        allowed = [*_librenms_mib_sync_vendors(list_platform_vendor_names(conn)), "Standard"]
        return {"success": True, "data": {**_librenms_sync_state, "repository": get_mib_repository_stats(conn, allowed_vendors=allowed), "librenms_rule_count": int((rc["count"] if rc else 0) or 0)}}
@router.post("/platform-registry/mibs/reset-builtin")
def reset_builtin_snmp_mibs(user=require_role("Operator")):
    count = reset_builtin_mibs()
    return {"success": True, "message": f"Successfully reloaded {count} built-in MIB modules", "count": count}
@router.get("/platform-registry/mibs/{mib_id}")
def get_snmp_mib_detail(mib_id: str, user=require_role("Viewer")):
    with _db() as conn:
        if not (detail := get_mib_detail(conn, mib_id)):
            raise HTTPException(status_code=404, detail="MIB module not found")
        return {"success": True, "data": detail}
@router.delete("/platform-registry/mibs/{mib_id}")
def remove_snmp_mib(mib_id: str, user=require_role("Operator")):
    with _db() as conn:
        if not delete_mib(conn, mib_id):
            raise HTTPException(status_code=404, detail="MIB module not found")
        conn.commit()
        return {"success": True, "message": "MIB module deleted"}
# Device CRUD & Onboarding
@router.post("/devices")
def create_device(device: dict = Body(...), user=require_role("Operator")):
    tenant_id, device_id = _tenant_id_from_authenticated_user(user), device.get('id') or str(uuid.uuid4())
    with _db() as conn:
        from core.license import enforce_quota
        enforce_quota(conn, "max_devices", increment=1, require_module="cmdb")
        platform, ppid, psrc, plock = _resolve_platform_binding(conn, device.get('platform_profile_id'), device.get('platform'), device_vendor=device.get('vendor'))
        try:
            try:
                with _savepoint(conn, "_nexora_dev_cred"):
                    cred_source, vault_path, cred_id = _upsert_device_credentials(conn, device_id, device)
            except Exception as exc:
                _logger.error("Failed to create credential row: %s", exc)
                cred_source, vault_path, cred_id = (device.get('credential_source') or 'local').lower(), device.get('vault_path', ''), ''
            row_vals = {
                'id': device_id, 'tenant_id': tenant_id, 'hostname': device.get('hostname'), 'ip_address': device.get('ip_address'),
                'platform': platform, 'status': device.get('status', 'pending'), 'compliance': device.get('compliance', 'unknown'),
                'username': device.get('username'), 'password': '', 'sn': device.get('sn', ''), 'model': device.get('model', ''),
                'version': device.get('version', ''), 'role': device.get('role', ''), 'site': device.get('site', ''),
                'uptime': device.get('uptime', '0d 0h'), 'connection_method': device.get('connection_method', 'ssh'),
                'snmp_community': '', 'snmp_port': device.get('snmp_port', 161), 'lifecycle_status': device.get('lifecycle_status', 'staging'),
                'enable_password': '', 'priv_username': device.get('priv_username', ''), 'credential_source': cred_source,
                'vault_path': vault_path, 'normal_username': device.get('normal_username', ''), 'normal_password': '',
                'admin_username': device.get('admin_username', ''), 'admin_password': '', 'auth_model': device.get('auth_model', 'single'),
                'device_category': device.get('device_category', ''), 'function': device.get('function', ''),
                'zone': device.get('zone', 'Unknown') or 'Unknown', 'power_watts': int(device.get('power_watts') or 0),
                'credential_id': cred_id, 'platform_profile_id': ppid or None, 'platform_source': psrc, 'platform_locked': plock,
            }
            conn.execute(f"INSERT INTO devices ({', '.join(row_vals)}) VALUES ({', '.join('?' for _ in row_vals)})", tuple(row_vals.values()))
            ssh_prof = normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile'))
            conn.execute('UPDATE devices SET site_id = ?, ssh_algorithm_profile = ? WHERE id = ?', (_resolve_device_site_id(conn, device.get('site_id'), device.get('site')), ssh_prof, device_id))
            tag_service.sync_device_status_tag(conn, device_id, device.get('status', 'pending'))
            _create_linked_asset_for_device(conn, device_id, device)
            bump_read_versions(conn, ('interfaces', 'vlans', 'bindings'))
            conn.commit(); _trigger_monitoring_sync()
            new_dev = conn.execute('SELECT * FROM devices WHERE id = ?', (device_id,)).fetchone()
            _audit('DEVICE_CREATE', f"Created device {device.get('hostname')}", actor_username=user.get('username') or 'system', actor_role=user.get('role') or 'Operator', target_id=device_id, target_name=device.get('hostname'), device_id=device_id, details={'ip_address': device.get('ip_address'), 'platform': platform, 'platform_profile_id': ppid or None, 'ssh_algorithm_profile': ssh_prof})
            return _sanitize_device_item(dict(new_dev))
        except Exception as e:
            _rollback_quiet(conn)
            return JSONResponse(status_code=500, content={"status": "error", "error": str(e)})
@router.delete("/devices/{device_id}")
def delete_device(device_id: str, user=require_role("Administrator")):
    auth_user = _require_auth_user(user)
    with _db() as conn:
        try:
            row = conn.execute(
                "SELECT d.id AS device_id, d.hostname, d.asset_id, d.device_group_id, d.tenant_id, "
                "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS resolved_site_id, "
                "COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id, "
                "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '') AS vlan_site_scope "
                "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
                (device_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail='Device not found')
            drow = dict(row)
            _enforce_device_row_scope(conn, auth_user, drow, 'delete')
            asset_id = str(drow['asset_id'] or '').strip()
            from api.assets import _invalidate_deleted_device_snmp_result_cache, cleanup_device_fk_references, _cleanup_telemetry_fk_references
            cleanup_device_fk_references(conn, device_id, asset_id=asset_id or None)
            conn.execute('DELETE FROM devices WHERE id = ?', (device_id,))
            if asset_id:
                now_iso = _utc_now()
                conn.execute("UPDATE pam_sessions SET archived = 1, updated_at = ? WHERE asset_id = ?", (now_iso, asset_id))
                conn.execute("UPDATE pam_access_requests SET updated_at = ? WHERE asset_id = ?", (now_iso, asset_id))
                conn.execute('DELETE FROM pam_session_tokens WHERE asset_id = ?', (asset_id,))
                _cleanup_telemetry_fk_references(conn, asset_id=asset_id)
                if (rd_rows := conn.execute('SELECT id FROM rack_devices WHERE asset_id = ?', (asset_id,)).fetchall()):
                    from services import rack_service
                    for r in rd_rows:
                        rack_service.delete_rack_device(conn, r['id'], commit=False)
                conn.execute('DELETE FROM physical_assets WHERE id = ?', (asset_id,))
            from services.vlan_discovery_service import sync_observed_vlans
            sync_observed_vlans(conn=conn, site_scope=str(drow['vlan_site_scope'] or ''))
            bump_read_versions(conn, ('interfaces', 'vlans', 'bindings'))
            conn.commit(); _invalidate_deleted_device_snmp_result_cache([device_id]); _trigger_monitoring_sync()
            _audit('DEVICE_DELETE', f"Deleted device {drow['hostname'] or device_id}", severity='high', actor_username=auth_user.get('username') or 'system', actor_role=auth_user.get('role') or 'Administrator', target_id=device_id, target_name=drow['hostname'] or device_id, device_id=device_id)
            return {"status": "success"}
        except HTTPException:
            _rollback_quiet(conn); raise
        except Exception as e:
            _rollback_quiet(conn)
            return JSONResponse(status_code=500, content={"status": "error", "error": str(e)})
@router.put("/devices/{device_id}")
def update_device(device_id: str, device: dict = Body(...), user=require_role("Operator")):
    auth_user = _require_auth_user(user)
    with _db() as conn:
        try:
            erow = conn.execute(
                "SELECT d.*, pa.hostname AS asset_hostname, "
                "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS resolved_site_id, "
                "COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id "
                "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
                (device_id,),
            ).fetchone()
            if not erow:
                raise HTTPException(status_code=404, detail='Device not found')
            edev = dict(erow)
            _enforce_device_row_scope(conn, auth_user, edev, 'update')
            target_site_id = _resolve_device_site_id(conn, device.get('site_id'), device.get('site'))
            if target_site_id and target_site_id != str(edev.get('resolved_site_id') or ''):
                enforce_device_site_scope(conn, auth_user, target_site_id, action='update', resource_type='asset')
            clear_pb = 'platform_profile_id' in device and device.get('platform_profile_id') in (None, '') and str(device.get('platform_source') or '').upper() == 'LEGACY'
            platform, ppid, psrc, plock = _resolve_platform_binding(conn, device.get('platform_profile_id'), device.get('platform', erow['platform']), existing=edev, clear_existing=clear_pb, device_vendor=device.get('vendor') or edev.get('vendor'))
            cred_source, vault_path, cred_id = _upsert_device_credentials(conn, device_id, device, existing_row=edev, existing_cred_id=erow['credential_id'] or '')
            old_lc, new_lc = erow['lifecycle_status'] or 'staging', device.get('lifecycle_status') or erow['lifecycle_status'] or 'staging'
            ca = conn.execute('SELECT hostname FROM physical_assets WHERE id = ? FOR UPDATE', (edev['asset_id'],)).fetchone() if edev.get('asset_id') else None
            eff_hn = (str(ca['hostname'] or '').strip() if ca else '') or device.get('hostname', '')
            upd = {
                'hostname': eff_hn, 'ip_address': device.get('ip_address', ''), 'platform': platform, 'sn': device.get('sn', ''),
                'model': device.get('model', ''), 'version': device.get('version', ''), 'role': device.get('role', 'Unknown'),
                'site': device.get('site', ''), 'connection_method': device.get('connection_method', 'ssh'), 'username': device.get('username', ''),
                'password': '', 'current_config': device.get('current_config', ''), 'config_history': json.dumps(device.get('config_history', [])) if device.get('config_history') else '[]',
                'snmp_community': '', 'snmp_port': device.get('snmp_port', 161), 'lifecycle_status': new_lc, 'enable_password': '',
                'priv_username': device.get('priv_username', ''), 'credential_source': cred_source, 'vault_path': vault_path,
                'normal_username': device.get('normal_username', ''), 'normal_password': '', 'admin_username': device.get('admin_username', ''),
                'admin_password': '', 'auth_model': device.get('auth_model', 'single'), 'device_category': device.get('device_category', ''),
                'function': device.get('function', ''), 'zone': device.get('zone', 'Unknown') or 'Unknown',
                'power_watts': int(device.get('power_watts') or 0), 'credential_id': cred_id, 'platform_profile_id': ppid or None,
                'platform_source': psrc, 'platform_locked': plock, 'site_id': target_site_id,
            }
            conn.execute(f"UPDATE devices SET {', '.join(f'{k} = ?' for k in upd)} WHERE id = ?", (*upd.values(), device_id))
            if 'ssh_algorithm_profile' in device:
                prof = normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile'))
                conn.execute('UPDATE devices SET ssh_algorithm_profile = ? WHERE id = ?', (prof, device_id))
                if edev.get('asset_id'):
                    conn.execute('UPDATE physical_assets SET ssh_algorithm_profile = ? WHERE id = ?', (prof, edev['asset_id']))
            if erow['asset_id']:
                conn.execute('UPDATE physical_assets SET lifecycle_status = ?, device_category = ?, function = ?, zone = ?, updated_at = ? WHERE id = ?', (new_lc, device.get('device_category', ''), device.get('function', ''), device.get('zone', 'Unknown') or 'Unknown', _utc_now(), erow['asset_id']))
            bump_read_versions(conn, ('interfaces', 'vlans', 'bindings'))
            conn.commit(); _trigger_monitoring_sync()
            adetails = {'ip_address': device.get('ip_address'), 'platform': platform, 'platform_profile_id': ppid or None, 'ssh_algorithm_profile': normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile') if 'ssh_algorithm_profile' in device else edev.get('ssh_algorithm_profile')), **({'lifecycle_transition': f"{old_lc} → {new_lc}"} if old_lc != new_lc else {})}
            _audit('DEVICE_UPDATE', f"Updated device {eff_hn or device_id}" + (f" [lifecycle: {old_lc} → {new_lc}]" if old_lc != new_lc else ''), severity='high' if new_lc == 'production' and old_lc != 'production' else 'medium', actor_username=auth_user.get('username') or 'system', actor_role=auth_user.get('role') or 'Operator', target_id=device_id, target_name=eff_hn or device_id, device_id=device_id, details=adetails)
            return {"status": "success"}
        except HTTPException:
            _rollback_quiet(conn); raise
        except Exception as e:
            _rollback_quiet(conn)
            raise HTTPException(status_code=500, detail=str(e))
@router.post("/devices/{device_id}/onboard")
def device_onboard(device_id: str, payload: dict = Body(...), user=require_role("Operator")):
    auth_user = _require_auth_user(user)
    action, target_map = payload.get('action', ''), {'set_credentials': 'credentials_set', 'verify': 'verified', 'activate': 'active', 'reset': 'pending_credentials'}
    with _db() as conn:
        try:
            row = conn.execute(
                "SELECT d.id, d.id AS device_id, d.hostname, d.ip_address, d.platform, d.onboarding_status, "
                "d.credential_source, d.vault_path, d.credential_id, d.asset_id, d.device_group_id, d.tenant_id, "
                "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS resolved_site_id, "
                "COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id "
                "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
                (device_id,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail='Device not found')
            device, current = dict(row), dict(row).get('onboarding_status') or 'active'
            _enforce_device_row_scope(conn, auth_user, device, 'update')
            if action not in target_map:
                raise HTTPException(status_code=400, detail=f'Unknown onboarding action: {action}')
            target, allowed = target_map[action], _ONBOARDING_TRANSITIONS.get(current, set())
            if target not in allowed:
                raise HTTPException(status_code=409, detail=f"Cannot transition from '{current}' → '{target}'. Allowed: {sorted(allowed)}")
            now = _utc_now()
            if action == 'set_credentials':
                cs, vp, cid = _upsert_device_credentials(conn, device_id, payload, existing_row=device, existing_cred_id=device.get('credential_id') or '', include_snmp=False)
                conn.execute('UPDATE devices SET username = ?, password = ?, enable_password = ?, priv_username = ?, credential_source = ?, vault_path = ?, onboarding_status = ?, onboarding_updated_at = ?, credential_id = ? WHERE id = ?', (payload.get('username', ''), '', '', payload.get('priv_username', ''), cs, vp, target, now, cid, device_id))
            elif action == 'verify':
                from services.automation_service import AutomationService
                stored = conn.execute('SELECT * FROM devices WHERE id = ?', (device_id,)).fetchone()
                creds = resolve_device_credentials(dict(stored))
                try:
                    ok = AutomationService().test_connectivity(ip_address=stored['ip_address'], username=creds['username'], password=creds['password'], platform=stored['platform'] or 'cisco_ios')
                except Exception as exc:
                    _logger.warning("Onboard verify failed for %s: %s", device_id, exc); ok = False
                if not ok:
                    raise HTTPException(status_code=422, detail='Connectivity verification failed')
                conn.execute('UPDATE devices SET onboarding_status = ?, onboarding_updated_at = ? WHERE id = ?', (target, now, device_id))
            elif action == 'activate':
                conn.execute("UPDATE devices SET onboarding_status = ?, onboarding_updated_at = ?, status = 'online' WHERE id = ?", (target, now, device_id))
                tag_service.sync_device_status_tag(conn, device_id, 'online')
            else:
                conn.execute('UPDATE devices SET onboarding_status = ?, onboarding_updated_at = ? WHERE id = ?', (target, now, device_id))
            conn.commit()
            _audit('DEVICE_ONBOARD', f"Onboard {device.get('hostname', device_id)}: {current} → {target}", actor_username=auth_user.get('username') or 'system', actor_role=auth_user.get('role') or 'Operator', target_id=device_id, target_name=device.get('hostname', device_id), device_id=device_id)
            return {"status": "success", "onboarding_status": target}
        except HTTPException:
            _rollback_quiet(conn); raise
        except Exception:
            _rollback_quiet(conn)
            _logger.exception("Onboard action failed")
            raise HTTPException(status_code=500, detail="服务内部异常，请联系管理员查看后端日志")
# Password Rotation Endpoints
class PasswordRotationPolicyUpdate(BaseModel):
    auto_rotate_enabled: Optional[bool] = None
    interval_days: Optional[int] = Field(default=None, ge=1, le=3650)
    notify_days: Optional[int] = Field(default=None, ge=1, le=365)
    included_roles: Optional[list[str]] = None
@router.get("/devices/rotation/status")
def rotation_status(user=require_role("Administrator")):
    from services.password_rotation_service import get_rotation_status
    return {"success": True, "data": get_rotation_status()}
@router.get("/devices/rotation/credentials/{credential_id}/devices")
def rotation_credential_devices(credential_id: str, page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), keyword: str = Query(default='', max_length=200), platform: str = Query(default='', max_length=100), user=require_role("Administrator")):
    from services.password_rotation_service import list_credential_bound_devices
    return {"success": True, "data": list_credential_bound_devices(credential_id=credential_id, page=page, page_size=page_size, keyword=keyword, platform=platform)}
@router.get("/devices/rotation/policy")
def get_device_rotation_policy(user=require_role("Viewer")):
    from services.password_rotation_service import get_rotation_policy
    return {"success": True, "data": get_rotation_policy()}
@router.get("/devices/rotation/policy/impact")
def get_device_rotation_policy_impact(roles: Optional[str] = Query(default=None), user=require_role("Administrator")):
    from services.password_rotation_service import preview_rotation_policy_impact
    return {"success": True, "data": preview_rotation_policy_impact(included_roles=[r.strip() for r in roles.split(",") if r.strip()] if roles else None)}
@router.put("/devices/rotation/policy")
def update_device_rotation_policy(body: PasswordRotationPolicyUpdate, user: dict = require_role("Administrator")):
    from services.password_rotation_service import update_rotation_policy
    try:
        changed = update_rotation_policy(auto_rotate_enabled=body.auto_rotate_enabled, interval_days=body.interval_days, notify_days=body.notify_days, included_roles=body.included_roles, updated_by=user.get('username', 'admin'))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _audit('PASSWORD_ROTATION_POLICY_UPDATE', f"Updated password rotation policy: auto_rotate={changed['before']['auto_rotate_enabled']}->{changed['after']['auto_rotate_enabled']}, interval={changed['after']['interval_days']}d, notify={changed['after']['notify_days']}d, roles={changed['after']['included_roles']}", category='security', severity='high', actor_username=user.get('username', 'admin'), actor_role=user.get('role', 'Administrator'), target_type='password_rotation_policy', target_id='default', details={'before': changed['before'], 'after': changed['after']})
    return {"success": True, "data": changed['after']}
@router.get("/devices/rotation/expiring")
def rotation_expiring(days: Optional[int] = Query(default=None), user=require_role("Administrator")):
    from services.password_rotation_service import check_expiring
    return {"success": True, "data": check_expiring(days_ahead=days)}
@router.post("/devices/{device_id}/rotate-password")
def rotate_device_password(device_id: str, role: str = Query(default='admin'), user: dict = require_role("Administrator")):
    from services.password_rotation_service import rotate_password
    res = rotate_password(device_id, role=role)
    _audit('PASSWORD_ROTATE', res.get('message', ''), category='security', severity='high', status='success' if res['success'] else 'failure', actor_username=user.get('username', 'admin'), actor_role=user.get('role', 'Administrator'), target_id=device_id, device_id=device_id)
    return {"success": True, "data": res} if res['success'] else {"success": False, "message": res.get('message', 'Rotation failed')}
@router.post("/devices/rotation/rotate-all")
def rotate_all_passwords(role: str = Query(default='admin'), user: dict = require_role("Administrator")):
    from services.password_rotation_service import start_rotation_all
    run_id = start_rotation_all(role=role)
    _audit('PASSWORD_ROTATE_ALL', f'Bulk password rotation started (role={role})', category='security', severity='high', actor_username=user.get('username', 'admin'), actor_role=user.get('role', 'Administrator'), target_id='*')
    return {"success": True, "data": {"run_id": run_id}}
@router.get("/devices/rotation/rotate-all/{run_id}/progress")
def rotate_all_progress(run_id: str, user=require_role("Administrator")):
    from services.password_rotation_service import get_rotate_all_progress
    return {"success": True, "data": prog} if (prog := get_rotate_all_progress(run_id)) else {"success": False, "message": "run not found"}
def _lookup_device_role_secret(conn, device_id: str, role: str) -> tuple[dict | None, str, str | None]:
    if not (col := _ROLE_PWD_COLS.get(role)):
        return None, '', f"无效的角色类型: {role}"
    if not (row := conn.execute(f'SELECT id, asset_id, hostname, ip_address, {col} AS target_pwd FROM devices WHERE id = ?', (device_id,)).fetchone()):
        return None, '', "设备不存在"
    pwd = row['target_pwd']
    if not pwd and row['asset_id']:
        arow = conn.execute(f'SELECT {col} AS target_pwd FROM physical_assets WHERE id = ?', (row['asset_id'],)).fetchone()
        pwd = arow['target_pwd'] if arow else ''
    return (dict(row), str(pwd), None) if pwd else (dict(row), '', f"该角色 ({role}) 尚未设置或轮换密码")
@router.get("/devices/{device_id}/reveal-password")
def reveal_device_password(device_id: str, role: str = Query(default='admin'), user: dict = require_role("Administrator")):
    with _db() as conn:
        row, pwd, err = _lookup_device_role_secret(conn, device_id, role)
        if err or not row:
            return {"success": False, "message": err or "设备不存在"}
        if (decrypted := decrypt_credential(pwd)) is None:
            return {"success": False, "message": "密码解密失败，可能密钥不匹配"}
        _audit('PASSWORD_REVEAL', f"管理员查看了设备 {row['hostname']} 的 {role} 账号明文密码", category='security', severity='high', actor_username=user.get('username', 'admin'), actor_role=user.get('role', 'Administrator'), target_id=device_id, device_id=device_id, details={'role': role, 'source': 'device_local'})
        return {"success": True, "data": {"password": decrypted, "role": role}}
@router.post("/devices/{device_id}/reveal-password/copy")
def audit_device_password_copy(device_id: str, role: str = Query(default='admin'), user: dict = require_role("Administrator")):
    if role not in _ROLE_PWD_COLS:
        return {"success": False, "message": f"无效的角色类型: {role}"}
    with _db() as conn:
        row, _, err = _lookup_device_role_secret(conn, device_id, role)
        if err or not row:
            return {"success": False, "message": err or "设备不存在"}
        _audit('PASSWORD_COPY', f"管理员复制了设备 {row['hostname']} 的 {role} 账号密码", category='security', severity='high', actor_username=user.get('username', 'admin'), actor_role=user.get('role', 'Administrator'), target_id=device_id, device_id=device_id, details={'role': role, 'source': 'device_local'}, conn=conn)
        conn.commit()
        return {"success": True, "message": "已记录设备本地密码复制审计"}
# Connectivity, Import, SNMP Diagnostics, Operational Data
@router.post("/devices/connect")
def test_device_connection(payload: dict = Body(...), user=require_role("Operator")):
    auth_user = _require_auth_user(user)
    from services.automation_service import AutomationService
    from ping3 import ping
    resolved = _resolve_connection_target(payload, user=auth_user)
    hostname, ip_address, username, password = resolved.get('hostname'), resolved.get('ip_address'), resolved.get('username'), resolved.get('password')
    method, platform, check_mode = resolved.get('method', 'ssh'), resolved.get('platform', 'cisco_ios'), resolved.get('check_mode', 'quick')
    if not ip_address:
        raise HTTPException(status_code=400, detail="IP address is required")
    try:
        port = int(resolved['port']) if resolved.get('port') else (23 if method and method.lower() == 'telnet' else 22)
    except (ValueError, TypeError):
        port = 22
    logger.info(f"Testing connection to device: {hostname or ip_address} (IP: {ip_address}, Port: {port}, Platform: {platform}, User: {username}, Mode: {check_mode})")
    probe_out, stages, ping_ok = [], [], False
    try:
        pres = ping(ip_address, timeout=1.5)
        if pres is None or pres is False:
            probe_out.append(f"ICMP: no reply from {ip_address}"); stages.append(_build_probe_stage('icmp', False, 'ICMP unreachable', f'No ICMP reply from {ip_address}'))
        else:
            ping_ok, ms = True, round(float(pres) * 1000, 1)
            probe_out.append(f"ICMP: reachable in {ms} ms"); stages.append(_build_probe_stage('icmp', True, 'ICMP reachable', f'Replied from {ip_address}', ms))
    except Exception as err:
        probe_out.append(f"ICMP: probe error ({err})"); stages.append(_build_probe_stage('icmp', False, 'ICMP probe error', str(err)))
    tcp_ok, tcp_ms, tcp_err = _probe_tcp_port(ip_address, port)
    probe_out.append(f"TCP/{port}: reachable in {tcp_ms} ms" if tcp_ok else f"TCP/{port}: unreachable ({tcp_err})")
    stages.append(_build_probe_stage('tcp', tcp_ok, f'TCP/{port} reachable' if tcp_ok else f'TCP/{port} unreachable', f'Port {port} accepted a connection' if tcp_ok else (tcp_err or f'Port {port} is not reachable'), tcp_ms))
    lbl = hostname or ip_address
    if check_mode != 'deep':
        if tcp_ok:
            return {"status": "success", "message": f"{lbl} is reachable. ICMP responds and TCP/{port} is open." if ping_ok else f"{lbl} is reachable on TCP/{port}. ICMP may be filtered on the path.", "output": "\n".join(probe_out), "check_mode": "quick", "stages": stages}
        return JSONResponse(status_code=400, content={"detail": f"{lbl} did not pass the quick reachability test. ICMP {'ok' if ping_ok else 'failed'}, TCP/{port} is not reachable.", "output": "\n".join(probe_out), "check_mode": "quick", "stages": stages})
    if not tcp_ok:
        return JSONResponse(status_code=400, content={"detail": f"TCP/{port} is not reachable, so SSH login validation was skipped.", "output": "\n".join(probe_out), "check_mode": "deep", "stages": stages + [_build_probe_stage('ssh', False, 'SSH validation skipped', f'TCP/{port} was not reachable, so SSH login was skipped')]})
    if not username or not password:
        return JSONResponse(status_code=400, content={'detail': '设备缺少可用的 SSH 凭据，请先补充用户名和密码。', 'check_mode': 'deep', 'stages': stages + [_build_probe_stage('ssh', False, 'SSH validation skipped', '未找到可用的用户名或密码，无法执行登录校验。')]})
    dev_info = {'hostname': hostname, 'ip_address': ip_address, 'username': username, 'password': password, 'connection_method': method, 'platform': platform, 'ssh_algorithm_profile': resolved.get('ssh_algorithm_profile'), 'port': port}
    try:
        ok, err_msg = AutomationService(driver_type='mock' if ip_address in {'127.0.0.1', '0.0.0.0', 'localhost'} else 'netmiko').check_connectivity(dev_info)
        if ok:
            return {"status": "success", "message": f"Successfully connected to {lbl}", "output": "\n".join(probe_out + ["SSH login: success"]), "check_mode": "deep", "stages": stages + [_build_probe_stage('ssh', True, 'SSH login successful', f'Authenticated to {lbl}')]}
        return _build_ssh_failure_response(hostname, ip_address, err_msg, probe_out, stages, status_code=400, port=port)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Connection error for {lbl}: {e}", exc_info=True)
        return _build_ssh_failure_response(hostname, ip_address, str(e) if get_ssh_error_code(str(e)) else "服务内部异常，请联系管理员查看后端日志", probe_out, stages, status_code=500, port=port)
@router.post("/devices/import")
def import_devices(payload: dict = Body(...), user=require_role("Operator")):
    tenant_id, devices = _tenant_id_from_authenticated_user(user), payload.get('devices', [])
    if not isinstance(devices, list):
        raise HTTPException(status_code=400, detail="Invalid data format")
    with _db() as conn:
        try:
            rows = [(d.get('id') or str(uuid.uuid4()), tenant_id, d.get('hostname'), d.get('ip_address'), d.get('platform', 'unknown'), d.get('status', 'pending'), d.get('compliance', 'unknown'), d.get('sn', ''), d.get('model', ''), d.get('version', ''), d.get('role', ''), d.get('site', ''), d.get('uptime', '0d 0h'), d.get('connection_method', 'ssh')) for d in devices]
            if rows:
                from core.license import enforce_quota
                enforce_quota(conn, "max_devices", increment=len(rows), require_module="cmdb")
                cols = '(id, tenant_id, hostname, ip_address, platform, status, compliance, sn, model, version, role, site, uptime, connection_method)'
                if hasattr(conn, 'execute_values_batch'):
                    conn.execute_values_batch(f'INSERT INTO devices {cols} VALUES ?', rows)
                else:
                    for rv in rows:
                        conn.execute(f"INSERT INTO devices {cols} VALUES ({', '.join('?' * 14)})", rv)
                for rv in rows:
                    tag_service.sync_device_status_tag(conn, rv[0], rv[5])
            bump_read_versions(conn, ('interfaces', 'vlans', 'bindings'))
            conn.commit(); _trigger_monitoring_sync()
            _audit('DEVICE_IMPORT', f"Imported {len(devices)} device(s)", actor_username=user.get('username') or 'system', actor_role=user.get('role') or 'Operator', target_type='device_batch', target_name=f"{len(devices)} devices", details={'count': len(devices)})
            return {"status": "success"}
        except HTTPException:
            _rollback_quiet(conn); raise
        except Exception as e:
            _rollback_quiet(conn)
            return JSONResponse(status_code=500, content={"status": "error", "error": str(e)})
async def _run_librenms_rule_probe(device: dict) -> tuple[dict, Mapping, Mapping | None, list]:
    from services.snmp_hardware_poller_service import inspect_librenms_hardware_rules
    from services.librenms_source_policy import is_trusted_hardware_sensor, verify_bundled_rule
    probe = await inspect_librenms_hardware_rules(device)
    identity = probe.get("identity") if isinstance(probe.get("identity"), Mapping) else {}
    rule = probe.get("rule") if isinstance(probe.get("rule"), Mapping) else None
    if not probe.get("rule_verified") and not verify_bundled_rule(rule or {}):
        rule = None
    return probe, identity, rule, [s for s in (probe.get("sensors") or []) if isinstance(s, Mapping) and is_trusted_hardware_sensor(s)]
def _load_device_with_scope(device_id: str, user) -> dict:
    with _db() as conn:
        return _load_device(conn, device_id, user, scope_fn=_assert_snmp_diagnostic_device_scope)

@router.post("/devices/{device_id}/snmp-test")
async def snmp_test(device_id: str, user=require_role("Operator")):
    device = await asyncio.to_thread(_load_device_with_scope, device_id, user)
    probe, identity, rule, sensors = await _run_librenms_rule_probe(device)
    reachable = any(str(identity.get(k) or "").strip() for k in ("sys_name", "sys_descr", "sys_object_id"))
    return {
        "success": reachable, "ip": str(device.get("ip_address") or ""),
        **{k: str(identity.get(k) or "") for k in ("sys_name", "sys_descr", "sys_object_id")},
        "response_ms": None, "error": "No SNMP system identity was returned" if not reachable else None,
        "hardware_metrics": {}, "metric_details": {}, "hardware_collection_status": str(probe.get("status") or "unknown"),
        "snmp_discovery_status": "matched" if rule else "unsupported", "collection_mode": "pinned_librenms_rule_diagnostic",
        "rule": rule, "rule_source_path": str((rule or {}).get("source_path") or ""), "rule_source_commit": str((rule or {}).get("source_commit") or ""),
        "sensor_count": len(sensors), "sensors": sensors, "category_results": probe.get("category_results") or [],
    }
def _assert_snmp_diagnostic_device_scope(user: dict, device: dict) -> None:
    if not isinstance(user, dict):
        raise HTTPException(status_code=403, detail="Authenticated device scope is required")
    if user.get("role") == "Administrator":
        return
    uten, dten = str(user.get("tenant_id") or "").strip(), str(device.get("site_tenant_id") or device.get("tenant_id") or "").strip()
    if TENANT_ISOLATION_ENABLED and (not uten or not dten or uten != dten):
        raise HTTPException(status_code=403, detail={"code": "RESOURCE_SCOPE_DENIED", "message": "Device belongs to another or unscoped tenant"})
    if not authorize_resource(user, "asset", "view", tenant_id=dten, site_id=str(device.get("resolved_site_id") or device.get("site_id") or device.get("site") or "").strip(), device_group_id=str(device.get("device_group_id") or "").strip()):
        raise HTTPException(status_code=403, detail={"code": "RESOURCE_SCOPE_DENIED", "message": "Insufficient permission for this device scope"})
def _find_snmp_walk_targets(*, device_id: str = "", ip: str = "", user: dict | None = None) -> list[dict[str, Any]]:
    ndid, nip = str(device_id or "").strip(), str(ip or "").strip()
    if bool(ndid) == bool(nip):
        return []
    where_sql, params = ("d.id = ?", (ndid,)) if ndid else ("(d.ip_address = ? OR pa.management_ip = ?)", (nip, nip))
    with _db() as conn:
        rows = conn.execute(f"SELECT d.*, {_DEVICE_SITE_EXPR} AS resolved_site_id, s.tenant_id AS site_tenant_id FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = {_DEVICE_SITE_EXPR} WHERE {where_sql} ORDER BY d.id LIMIT 2", params).fetchall()
    targets = [dict(r) for r in rows]
    if user is not None:
        for t in targets: _assert_snmp_diagnostic_device_scope(user, t)
    return targets
def _require_snmp_device_target(payload: dict, user, *, err_code: str, err_msg: str, require_str: bool = False) -> dict[str, Any]:
    val = payload.get("device_id") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or set(payload) != {"device_id"} or (require_str and not isinstance(val, str)) or not str(val or "").strip():
        raise HTTPException(status_code=400, detail={"code": err_code, "message": err_msg})
    if not (targets := _find_snmp_walk_targets(device_id=str(val).strip(), user=user)):
        raise HTTPException(status_code=404, detail={"code": "DEVICE_NOT_FOUND", "message": "Managed device not found"})
    return targets[0]
@router.get("/platform-registry/snmp-walk-target")
def resolve_snmp_walk_target(ip: str = Query(..., min_length=1, max_length=128), user=require_role("Operator")):
    if not (targets := _find_snmp_walk_targets(ip=ip.strip(), user=user)):
        raise HTTPException(status_code=404, detail={"code": "DEVICE_NOT_FOUND", "message": "IP not found in managed devices"})
    if len(targets) != 1:
        raise HTTPException(status_code=409, detail={"code": "DEVICE_IP_AMBIGUOUS", "message": "IP resolves to more than one managed device"})
    t = targets[0]
    return {"success": True, "data": {"ip": str(t.get("ip_address") or ip).strip(), "device_id": str(t.get("id") or ""), "hostname": str(t.get("hostname") or "")}}
@router.post("/platform-registry/snmp-librenms-rule-test")
async def test_librenms_rule_probe(payload: dict = Body(...), user=require_role("Operator")):
    device = await asyncio.to_thread(_require_snmp_device_target, payload, user, err_code="MANUAL_OID_PROBE_DISABLED", err_msg="Only a managed device_id is accepted; custom OIDs and target credentials are disabled.")
    probe, identity, rule, sensors = await _run_librenms_rule_probe(device)
    return {"success": bool(rule), "data": {"status": str(probe.get("status") or "unknown"), "message": str(probe.get("reason") or probe.get("message") or ""), "identity": dict(identity), "rule": dict(rule) if rule else None, "rule_source_path": str((rule or {}).get("source_path") or ""), "rule_source_commit": str((rule or {}).get("source_commit") or ""), "sensor_count": len(sensors), "sensors": sensors, "category_results": probe.get("category_results") or []}}
@router.post("/platform-registry/snmp-hardware-discovery-test")
async def test_snmp_hardware_discovery(payload: dict = Body(...), user=require_role("Operator")):
    from services.librenms_diagnostic_service import diagnose_librenms_hardware
    device = await asyncio.to_thread(_require_snmp_device_target, payload, user, err_code="DEVICE_ID_REQUIRED", err_msg="A managed device_id is required")
    return {"success": True, "data": await diagnose_librenms_hardware(device)}
@router.post("/platform-registry/snmp-scrape-health-diagnostic")
async def test_snmp_scrape_health_diagnostic(payload: dict = Body(...), user=require_role("Operator")):
    from services.snmp_scrape_health_service import diagnose_device_scrape_health
    device = await asyncio.to_thread(_require_snmp_device_target, payload, user, err_code="DEVICE_ID_REQUIRED", err_msg="Only a managed device_id is accepted for this diagnostic.", require_str=True)
    return {"success": True, "data": await asyncio.to_thread(diagnose_device_scrape_health, device)}
@router.post("/platform-registry/snmp-system-lldp-test")
async def test_snmp_system_lldp(payload: dict = Body(...), user=require_role("Operator")):
    device = await asyncio.to_thread(_require_snmp_device_target, payload, user, err_code="DEVICE_ID_REQUIRED", err_msg="Only a managed device_id is accepted for this diagnostic.", require_str=True)
    from services.snmp_service import SYS_CONTACT, SYS_DESCR, SYS_LOCATION, SYS_NAME, SYS_OBJECT_ID, SYS_UPTIME, _snmp_get_versioned, collect_snmp_lldp_neighbors, parse_snmp_uptime_seconds
    system_info: dict[str, Any] = dict.fromkeys(("sys_name", "sys_descr", "sys_object_id", "sys_uptime", "uptime", "uptime_seconds", "sys_location", "sys_contact"))
    lldp: dict[str, Any] = {"status": "unsupported", "neighbors": [], "truncated_oids": [], "max_rows": None, "message": "Bound SNMP credentials are unavailable."}
    data: dict[str, Any] = {"device_id": str(device.get("id") or payload["device_id"].strip()), "hostname": str(device.get("hostname") or "").strip(), "host": str(device.get("ip_address") or "").strip(), "version": None, "status": "unsupported", "system_info": system_info, "lldp": lldp}
    try:
        creds = await asyncio.to_thread(resolve_collector_credentials, device)
        sc = creds.get("snmp") if isinstance(creds, Mapping) else None
        if not isinstance(sc, Mapping):
            raise ValueError("SNMP credential profile is unavailable")
        data["host"] = host = str(sc.get("server") or device.get("ip_address") or "").strip()
        try:
            version, tcreds = _snmp_request_transport(sc)
        except HTTPException:
            data["version"] = _SNMP_VERSION_ALIASES.get(str(sc.get("version") or "").strip().casefold())
            return {"success": True, "data": data}
        data["version"], port = version, int(sc.get("port") or 161)
        if not host:
            data["status"] = "failed"; lldp.update({"status": "failed", "message": "The bound SNMP target is unavailable."})
            return {"success": True, "data": data}
        async def _read_scalar(name: str, oid: str) -> tuple[str, Optional[str]]:
            try:
                v = await asyncio.wait_for(_snmp_get_versioned(host, tcreds, oid, port, version), timeout=SNMP_COLLECTION_TIMEOUT_SECONDS)
                return name, str(v).strip() if v is not None and str(v).strip() else None
            except Exception:
                return name, None
        system_info.update(dict(await asyncio.gather(*(_read_scalar(n, o) for n, o in (("sys_name", SYS_NAME), ("sys_descr", SYS_DESCR), ("sys_object_id", SYS_OBJECT_ID), ("sys_uptime", SYS_UPTIME), ("sys_location", SYS_LOCATION), ("sys_contact", SYS_CONTACT))))))
        if (raw_up := system_info["sys_uptime"]):
            up_s = system_info["uptime_seconds"] = parse_snmp_uptime_seconds(raw_up)
            if up_s is not None:
                d, rem = divmod(int(up_s), 86400); h, rem = divmod(rem, 3600); m, s = divmod(rem, 60)
                system_info["uptime"] = f"{d}d {h}h {m}m {s}s"
            else:
                system_info["uptime"] = raw_up
        try:
            nres = await asyncio.wait_for(collect_snmp_lldp_neighbors(host, tcreds, port=port, version=version, timeout=SNMP_COLLECTION_TIMEOUT_SECONDS, max_rows=None), timeout=SNMP_COLLECTION_TIMEOUT_SECONDS)
            neighbors, lst = [dict(i) for i in nres if isinstance(i, Mapping)], str(getattr(nres, "collection_status", "success") or "success")
            lst = lst if lst in {"success", "partial", "unsupported", "failed"} else "success"
            lldp.update({"status": lst, "neighbors": neighbors, "truncated_oids": list(getattr(nres, "truncated_oids", []) or []), "max_rows": None, "message": "LLDP collection was partial because one or more walks failed or timed out." if lst == "partial" else ("LLDP collection completed; no neighbors were returned." if not neighbors else "")})
        except Exception as exc:
            et = str(exc).casefold()
            to = isinstance(exc, TimeoutError) or type(exc).__name__.casefold() == "timeouterror" or "timeout" in et or "timed out" in et
            lldp.update({"status": "failed", "neighbors": [], "truncated_oids": [], "message": "LLDP collection timed out before all LLDP tables were read." if to else f"LLDP collection failed ({type(exc).__name__})."})
        svals = [system_info.get(k) for k in ("sys_name", "sys_descr", "sys_object_id")]
        sst = "success" if all(v is not None for v in svals) else ("partial" if any(v is not None for v in svals) else "failed")
        data["status"] = "success" if sst == "success" and lldp["status"] == "success" else ("partial" if sst in {"success", "partial"} or lldp["status"] in {"success", "partial"} else "failed")
    except Exception:
        data["status"] = "failed"; lldp.update({"status": "failed", "message": "Bound SNMP credentials could not be resolved."})
    return {"success": True, "data": data}
def test_snmp_walk(payload: dict = Body(default={}), user=require_role("Operator")): _gone("MANUAL_OID_WALK_REMOVED", "Arbitrary OID walks are retired; use the pinned LibreNMS rule diagnostic.")
@router.post("/platform-registry/snmp-walk-test")
def _retired_snmp_walk_route(payload: dict = Body(default={}), user=require_role("Operator")): return test_snmp_walk(payload, user)
def test_snmp_hardware_metrics(payload: dict = Body(default={}), user=require_role("Operator")): _gone("LIBRENMS_RULES_ONLY", "Custom SNMP OID definitions are retired.")
def test_snmp_system_info(payload: dict = Body(default={}), user=require_role("Operator")): _gone("LIBRENMS_RULES_ONLY", "System information is read through the pinned LibreNMS rule diagnostic.")
router.add_api_route("/platform-registry/snmp-hardware-test", test_snmp_hardware_metrics, methods=["POST"])
router.add_api_route("/platform-registry/snmp-system-info-test", test_snmp_system_info, methods=["POST"])
@router.post("/devices/quick-ops-capabilities")
def get_quick_ops_capabilities(payload: dict = Body(default={}), user=require_role("Operator")):
    device_ids = payload.get("device_ids") if isinstance(payload, dict) else None
    if not isinstance(device_ids, list):
        raise HTTPException(status_code=400, detail="device_ids must be a list")
    from services.quick_ops_capability_service import evaluate_quick_ops_capabilities
    try:
        return {"success": True, "data": evaluate_quick_ops_capabilities([str(i) for i in device_ids if i is not None], user=user, authorize_device=_assert_operational_data_device_scope)}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        _logger.exception("Failed to evaluate quick-ops capabilities")
        raise HTTPException(status_code=500, detail=f"Capability evaluation failed: {exc}") from exc
@router.post("/devices/quick-ops-capabilities/reprobe")
def reprobe_quick_ops_capabilities(payload: dict = Body(default={}), user=require_role("Operator")):
    device_ids = payload.get("device_ids") if isinstance(payload, dict) else None
    action_code = str(payload.get("action_code") or "").strip() or None if isinstance(payload, dict) else None
    if not isinstance(device_ids, list) or not device_ids:
        raise HTTPException(status_code=400, detail="device_ids must be a non-empty list")
    clean_ids = [str(i).strip() for i in device_ids if str(i or "").strip()]
    if not clean_ids or len(clean_ids) > 200:
        raise HTTPException(status_code=400, detail="device_ids must contain between 1 and 200 IDs")
    with _db() as conn:
        rows = conn.execute(f"SELECT * FROM devices WHERE id IN ({', '.join(['?'] * len(clean_ids))})", tuple(clean_ids)).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="No matching devices found")
    authorized_ids = []
    for row in rows:
        dev = dict(row); _assert_operational_data_device_scope(user, dev); authorized_ids.append(str(dev["id"]))
    from services.quick_ops_capability_service import clear_device_action_capabilities, evaluate_quick_ops_capabilities
    try:
        cleared = clear_device_action_capabilities(authorized_ids, action_code=action_code)
    except Exception as exc:
        _logger.exception("Failed to clear quick-ops capabilities")
        raise HTTPException(status_code=500, detail="Failed to reset cached device capabilities") from exc
    return {"success": True, "cleared": cleared, "data": evaluate_quick_ops_capabilities(authorized_ids, user=user, authorize_device=_assert_operational_data_device_scope)}
@router.post("/devices/{device_id}/operational-data")
def collect_device_operational_data(device_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    with _db() as conn:
        device_info = _load_device(conn, device_id, user, scope_fn=_assert_operational_data_device_scope)
    categories = payload.get('categories') if isinstance(payload, dict) else None
    auth_role, qname = (payload.get('auth_role', 'auto') if isinstance(payload, dict) else 'auto'), (payload.get('name') or f"Quick Query: {', '.join(categories or [])}")
    try:
        res = collect_operational_data(device_info, categories=categories, auth_role=auth_role, policy_override_categories=set(categories) if categories else None, allow_auto_table=True)
        _record_instant_execution(device_id, qname, [], 'completed', platform=device_info.get('platform', 'unknown'), result_payload=res, device_info=device_info)
        return res
    except ValueError as exc:
        _logger.exception("Failed operational-data collection for device %s", device_id)
        _record_instant_execution(device_id, qname, [], 'failed', platform=device_info.get('platform', 'unknown'), error=str(exc), device_info=device_info)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        _record_instant_execution(device_id, qname, [], 'failed', platform=device_info.get('platform', 'unknown'), error=str(exc), device_info=device_info)
        if (ssh_resp := _build_device_operation_ssh_failure_response(device_info, str(exc), 'operational-data')):
            return ssh_resp
        raise HTTPException(status_code=500, detail=f'Operational data collection failed: {exc}')
@router.post("/devices/{device_id}/parsed-command")
def collect_device_parsed_command(device_id: str, payload: dict = Body(default={}), user=require_role("Operator")):
    command = payload.get('command') if isinstance(payload, dict) else None
    if not isinstance(command, str) or not command.strip():
        raise HTTPException(status_code=400, detail='Command is required')
    commands = [line.strip() for line in command.splitlines() if line.strip()]
    if not commands or len(commands) > 20:
        raise HTTPException(status_code=400, detail='A query may contain between 1 and 20 commands')
    if str(payload.get('auth_role') or 'normal').strip().lower() not in {'normal', 'auto'}:
        raise HTTPException(status_code=403, detail='查询操作只能使用普通设备账号')
    with _db() as conn:
        device_info = _load_device(conn, device_id, user, scope_fn=_assert_operational_data_device_scope)
    from services.platform_registry_service import PlatformRegistryError, execute_platform_action, preview_platform_action, resolve_device_action_code
    action_codes = []
    try:
        for req_cmd in commands:
            if not (ac := resolve_device_action_code(device_id, req_cmd)):
                raise HTTPException(status_code=403, detail='命令未绑定到当前已发布平台动作，只能执行已发布的只读操作')
            preview_platform_action(device_id, ac, user=user); action_codes.append(ac)
    except PlatformRegistryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    records, raw_outputs, failures = [], [], []
    meta: dict[str, Any] = {'parser': 'platform-registry', 'parser_platform': device_info.get('platform') or '', 'parse_status': 'unmatched'}
    exec_name = str(payload.get('name') or 'Published Platform Action Query')
    try:
        for req_cmd, ac in zip(commands, action_codes):
            try:
                result = execute_platform_action(device_id, ac, user=user, include_raw_output=True, allow_auto_table=True)
            except PlatformRegistryError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            records.extend(result.get('records') or []); raw_outputs.append({'command': req_cmd, 'output': str(result.get('raw_output') or '')})
            for k in ('parser', 'parser_platform', 'parse_status', 'template', 'template_source', 'template_action_code', 'parser_message'):
                if result.get(k): meta[k] = str(result[k])
            if not result.get('success'):
                failures.append(str(result.get('error') or result.get('error_code') or 'Query failed'))
        ok, err_str = not failures, ('; '.join(failures) if failures else '')
        if records and meta['parse_status'] == 'unmatched': meta['parse_status'] = 'matched'
        cat_entry = {'key': str(payload.get('name') or 'custom_command'), 'success': ok, 'commands': commands, 'records': records, 'count': len(records), 'raw_outputs': raw_outputs, **meta, 'command_source': 'platform_registry', 'error': err_str}
        resp = {'success': ok, 'device': {k: device_info.get(k) for k in ('id', 'hostname', 'ip_address', 'platform')}, 'categories': [cat_entry], 'records': records, 'count': len(records), 'raw_output': '\n'.join(i['output'] for i in raw_outputs), 'error': err_str}
        _record_instant_execution(device_id, exec_name, commands, 'completed' if ok else 'failed', platform=device_info.get('platform') or 'unknown', result_payload=resp, device_info=device_info)
        return resp
    except HTTPException:
        raise
    except Exception as exc:
        _record_instant_execution(device_id, exec_name, commands, 'failed', platform=device_info.get('platform') or 'unknown', error=str(exc), device_info=device_info)
        if (ssh_resp := _build_device_operation_ssh_failure_response(device_info, str(exc), 'parsed-command')):
            return ssh_resp
        raise HTTPException(status_code=500, detail='Published platform action failed') from exc
