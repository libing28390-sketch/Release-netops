"""configs.py - Config Snapshot API."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import difflib
import hashlib
import json
import logging
import os
import re
import time as _time
import uuid
from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from core.rbac import enforce_resource_scope, require_role
from core.scheduler_lock import synchronized_scheduler_job
from core.scheduler_manager import scheduler
from database import get_db_connection
from services import config_backup_policy_service
from services.audit_service import log_audit_event
from services.config_search_service import redact_config_line
from services.config_snapshot_storage import (
    CONFIG_CONTENT_TYPE, LEGACY_BACKUP_ROOT, delete_snapshot_object,
    object_key_for_snapshot, put_snapshot_content, read_legacy_content,
    read_snapshot_content, write_config_spool,
)
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate, enforce_device_site_scope
from services.storage_service import StorageError, StorageNotFound, build_storage_service
logger = logging.getLogger(__name__)
router = APIRouter()
BACKUP_ROOT = LEGACY_BACKUP_ROOT
MOCK_IPS = {'127.0.0.1', '0.0.0.0', 'localhost'}
SCHEDULE_KEY, DEFAULT_SCHEDULE = 'backup_schedule', {'enabled': True, 'cron': '0 2 * * *'}
RETENTION_KEY, DEFAULT_RETENTION = 'backup_retention', {'max_days': 90, 'max_per_device': 30}
BACKUP_CONCURRENCY = int(os.environ.get('BACKUP_CONCURRENCY', '10'))
_backup_runs: dict[str, dict] = {}
_license_policy_revision_seen: int | None = None
_MANUAL_BACKUP_ALLOWED_TRIGGERS = {'manual', 'retry'}
_NON_SERVER_ASSET_SQL = "LOWER(COALESCE(NULLIF(TRIM(pa.asset_type), ''), 'network_device')) NOT IN ('server', 'host', 'physical_server')"
_PUBLISHED_BACKUP_ACTION_SQL = (
    "EXISTS (SELECT 1 FROM platform_profiles bp JOIN platform_releases br ON br.id = bp.current_release_id AND br.status = 'PUBLISHED' "
    "JOIN platform_release_actions ba ON ba.release_id = br.id AND ba.action_code = 'get_running_config' "
    "WHERE bp.id = d.platform_profile_id AND UPPER(COALESCE(bp.status, 'ACTIVE')) <> 'ARCHIVED')"
)
_SITE_EXPR_SQL = "COALESCE(NULLIF(TRIM(s.site_name), ''), NULLIF(TRIM(s.site_code), ''), NULLIF(TRIM(d.site), ''), 'Unassigned')"
_SITE_JOIN_SQL = "s.id = d.site_id OR (COALESCE(NULLIF(TRIM(d.site_id), ''), '') = '' AND (s.id = d.site OR s.site_code = d.site OR s.site_name = d.site))"
_RUN_DEVICE_FROM = f"FROM config_backup_run_devices rd LEFT JOIN devices d ON d.id = rd.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id"
_RUN_COUNT_KEYS = ('total_devices', 'success_count', 'failed_count', 'skipped_count')
_CANDIDATE_PROFILE_SQL = (
    "COALESCE(NULLIF(pa.asset_type, ''), 'network_device') AS asset_type, "
    "bp.vendor AS backup_profile_vendor, bp.platform_code AS backup_profile_platform_code, "
    f"bp.parser_platform AS backup_profile_parser_platform, ({_PUBLISHED_BACKUP_ACTION_SQL}) AS has_published_backup_action"
)
_LATEST_SNAP_JOIN = (
    "INNER JOIN (SELECT device_id, MAX(timestamp) AS max_ts FROM config_snapshots GROUP BY device_id) {alias} "
    "ON {cs}.device_id = {alias}.device_id AND {cs}.timestamp = {alias}.max_ts"
)
_VOLATILE_CONFIG_PATTERNS = (
    re.compile(r'^\s*!?\s*(last configuration change|current configuration|time source is)', re.I),
    re.compile(r'^\s*#\s*(last commit|generated at)', re.I),
    re.compile(r'^\s*(?:return|end)\s*$', re.I),
    re.compile(r'^\s*(?:<[A-Za-z0-9_.:-]{1,128}>?|\[[A-Za-z0-9_.:-]{1,128}\]?)\s*$', re.I),
    re.compile(r'^\s*[A-Za-z0-9_.:-]+(?:\([^)]*\))?[#>]\s*$', re.I),
)
_VENDOR_TOKENS = ((('cisco',), 'Cisco'), (('juniper', 'junos'), 'Juniper'), (('huawei',), 'Huawei'), (('h3c', 'comware'), 'H3C'), (('arista', 'eos'), 'Arista'), (('ruijie', 'rgos'), 'Ruijie'))
_INTEGRITY_ERROR_DETAILS = {'empty_output': '设备返回内容为空', 'command_error_output': '执行配置命令报错（权限不足或命令不支持）', 'suspiciously_short': '配置输出行数过少，未通过完整性校验'}
_RUN_DROP_FIELDS = ('tftp_status', 'tftp_server', 'tftp_log', 'tftp_uploaded_count')
@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _is_admin(user) -> bool:
    return isinstance(user, dict) and user.get('role') == 'Administrator'
def _redact_config_text(content: str) -> str:
    return '\n'.join(redact_config_line(line) for line in str(content or '').split('\n'))
def _get_live_license_status():
    """Return LicenseStatus synced with persisted policy_revision (fail closed)."""
    global _license_policy_revision_seen
    from core.license import get_license_status, get_live_policy_revision
    live_rev = int(get_live_policy_revision())
    if _license_policy_revision_seen is None or live_rev != _license_policy_revision_seen:
        status = get_license_status(force_refresh=True)
        _license_policy_revision_seen = live_rev
    else:
        status = get_license_status()
        if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
        raise RuntimeError(f'policy_revision mismatch (live={live_rev}, cached={getattr(status, "policy_revision", 0)})')
    return status
def _automation_access_allowed(
    device: dict | None = None,
    *,
    write: bool = False,
) -> tuple[bool, str, int]:
    """Check live policy_revision-aware automation entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    try:
        status = _get_live_license_status()
    except Exception:
        logger.exception("[Config Automation] Failed to verify live license status; failing closed")
        return False, 'license_check_failed', 0
    policy_rev = int(getattr(status, 'policy_revision', 0) or 0)
    if not status.has_module('automation'):
        return False, 'license_revoked', policy_rev
    if device is None:
        return True, '', policy_rev
    protocol = _resolve_config_backup_protocol(device)
    if can_access_device(status, 'automation', protocol=protocol, write=write):
        return True, protocol, policy_rev
    return False, f'protocol_not_allowed:{protocol}', policy_rev
def _require_live_automation_access(*, write: bool = False) -> int:
    """Fail closed immediately when live policy_revision revokes automation."""
    allowed, reason, policy_rev = _automation_access_allowed(write=write)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail={
                'code': 'LICENSE_MODULE_DISABLED',
                'module': 'automation',
                'reason': reason,
                'policy_revision': policy_rev,
                'message': 'Automation entitlement is not active',
            },
        )
    return policy_rev
def _resolve_config_backup_protocol(device: dict) -> str:
    raw = str(device.get('connection_method') or '').strip().lower()
    if raw == 'telnet':
        return 'telnet'
    if raw in ('', 'ssh'):
        return 'ssh'
    return raw
def _config_basic_access_allowed(
    device: dict | None = None,
    *,
    write: bool = False,
    allow_automation: bool = False,
) -> tuple[bool, str, int]:
    """Check live policy_revision-aware config_basic entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    try:
        status = _get_live_license_status()
    except Exception:
        logger.exception("[Config Backup] Failed to verify live license status; failing closed")
        return False, 'license_check_failed', 0
    policy_rev = int(getattr(status, 'policy_revision', 0) or 0)
    has_basic = bool(status.has_module('config_basic'))
    has_auto = bool(allow_automation and status.has_module('automation'))
    if not has_basic and not has_auto:
        return False, 'license_revoked', policy_rev
    if device is None:
        if write:
            return False, 'write_not_permitted', policy_rev
        return True, '', policy_rev
    protocol = _resolve_config_backup_protocol(device)
    if has_basic and can_access_device(status, 'config_basic', protocol=protocol, write=write):
        return True, protocol, policy_rev
    if has_auto and can_access_device(status, 'automation', protocol=protocol, write=write):
        return True, protocol, policy_rev
    return False, f'protocol_not_allowed:{protocol}', policy_rev
def _require_live_config_basic_access(*, allow_automation: bool = True) -> int:
    """Fail closed immediately when live policy_revision revokes config_basic."""
    allowed, reason, policy_rev = _config_basic_access_allowed(allow_automation=allow_automation)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail={
                'code': 'LICENSE_MODULE_DISABLED',
                'module': 'config_basic',
                'reason': reason,
                'message': 'Configuration management entitlement is not active',
            },
        )
    return policy_rev
def _device_edit_scope_sql(conn, user, *, alias: str = 'd') -> tuple[str, list[str]]:
    if not isinstance(user, dict):
        return '1 = 0', []
    if _is_admin(user):
        return '', []
    scope = allowed_resource_scope(conn, user, 'asset', 'update')
    dev_pred, dev_params = device_scope_predicate(scope, device_alias=alias)
    clauses: list[str] = []
    params: list[str] = []
    if dev_pred:
        clauses.append(dev_pred)
        params.extend(str(v) for v in dev_params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        params.append(str(scope.tenant_id))
    return ' AND '.join(clauses), params
def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)
def _utc_now_iso() -> str:
    return _utc_now().isoformat()
def _cron_from_cfg(cfg: dict) -> str:
    return cfg['cron'] if 'cron' in cfg else f"{cfg.get('minute', 0)} {cfg.get('hour', 2)} * * *"
def _is_candidate(row: dict, checker) -> bool:
    return checker(
        row.get('vendor'), row.get('platform'), row.get('asset_type'),
        has_published_profile_action=bool(row.get('has_published_backup_action')),
        profile_vendor=row.get('backup_profile_vendor'),
        profile_platform_code=row.get('backup_profile_platform_code'),
        profile_parser_platform=row.get('backup_profile_parser_platform'),
    )
def _status_counts_sql(alias: str, *, include_unknown: bool = False) -> str:
    parts = [f"SUM(CASE WHEN {alias}.status = '{s}' THEN 1 ELSE 0 END) AS {s if include_unknown else f'{s}_count'}" for s in ('success', 'failed', 'skipped')]
    if include_unknown:
        parts.append(f"SUM(CASE WHEN {alias}.status IS NULL OR {alias}.status NOT IN ('success', 'failed', 'skipped') THEN 1 ELSE 0 END) AS unknown")
    return ', '.join(parts)

class SnapshotCreate(BaseModel):
    device_id: str
    hostname: str
    vendor: str
    content: str
    trigger: str = 'manual'
    author: str = 'admin'
    tag: str = ''

class ScheduleUpdate(BaseModel):
    enabled: bool
    cron: str = '0 2 * * *'
    hour: int | None = None
    minute: int | None = None

class RetentionUpdate(BaseModel):
    max_days: int = Field(default=90, ge=1, le=3650)
    max_per_device: int = Field(default=30, ge=1, le=5000)

class ManualBackupRequest(BaseModel):
    device_ids: list[str] = Field(default_factory=list, max_length=200)
    trigger: str = Field(default='manual', max_length=32)
    collect_startup_config: bool = False

class ManualSingleBackupRequest(BaseModel):
    trigger: str = Field(default='manual', max_length=32)
    collect_startup_config: bool = False
def _build_device_scope_tree(rows: list[dict]) -> list[dict]:
    root = {"id": "root", "kind": "root", "label": "All assets", "count": 0, "branch": {}, "children": []}
    def node(parent: dict, nid: str, kind: str, label: str, branch: dict) -> dict:
        found = next((i for i in parent["children"] if i["id"] == nid), None)
        if found is None:
            found = {"id": nid, "kind": kind, "label": label or "Unassigned", "count": 0, "branch": branch, "children": []}
            parent["children"].append(found)
        found["count"] += 1
        return found
    for row in rows:
        site_id = str(row.get("site_id") or "unassigned")
        asset_type = str(row.get("asset_type") or "network_device")
        category = str(row.get("device_category") or "other")
        role = str(row.get("device_role") or "unassigned")
        root["count"] += 1
        site = node(root, f"site:{site_id}", "site", str(row.get("site_name") or row.get("site_code") or "Unassigned site"), {"site_id": site_id})
        sb = site["branch"].get("site_id", "")
        asset = node(site, f"{site['id']}:type:{asset_type}", "type", asset_type, {"site_id": sb, "asset_type": asset_type})
        cat = node(asset, f"{asset['id']}:category:{category}", "category", category, {"site_id": sb, "asset_type": asset_type, "device_category": category})
        node(cat, f"{cat['id']}:role:{role}", "role", role, {"site_id": sb, "asset_type": asset_type, "device_category": category, "device_role": "" if role == "unassigned" else role})
    return [root]
def _normalize_config_content(content: str) -> str:
    """Normalize volatile whitespace/timestamps while preserving configuration order."""
    lines = [
        redact_config_line(line)
        for raw in str(content or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
        if (line := raw.rstrip()).strip() and not any(p.search(line) for p in _VOLATILE_CONFIG_PATTERNS)
    ]
    return '\n'.join(lines).strip() + '\n'
def _config_snapshot_metadata(content: str) -> dict:
    raw = str(content or '')
    normalized = _normalize_config_content(raw)
    lines = raw.replace('\r\n', '\n').replace('\r', '\n').splitlines()
    non_empty = [line for line in lines if line.strip()]
    error_markers = ('% invalid input', '% authorization failed', 'permission denied', 'command not found', 'connection timed out')
    reason = 'empty_output' if not non_empty else ('command_error_output' if any(m in raw.lower() for m in error_markers) else ('suspiciously_short' if len(raw.encode('utf-8')) < 64 or len(non_empty) < 3 else ''))
    integrity = 'invalid' if reason else 'verified'
    return {
        'raw_hash': hashlib.sha256(raw.encode('utf-8')).hexdigest(),
        'normalized_hash': hashlib.sha256(normalized.encode('utf-8')).hexdigest(),
        'line_count': len(lines),
        'section_count': sum(1 for line in non_empty if line == line.lstrip() and not line.startswith(('!', '#', 'Building configuration'))),
        'integrity_status': integrity,
        'lifecycle_status': 'fingerprinted' if integrity == 'verified' else 'stored_raw',
        'normalizer_version': 'ncm-v3',
        'truncation_reason': reason,
    }
def _snapshot_scope_filter(conn, user) -> tuple[str, list[str]]:
    if not isinstance(user, dict):
        return '1 = 0', []
    if user.get('role') == 'Administrator':
        return '', []
    scope = allowed_resource_scope(conn, user, 'asset', 'view')
    dev_pred, dev_params = device_scope_predicate(scope, device_alias='snapshot_scope_device')
    clauses = [dev_pred] if dev_pred else []
    params = [str(v) for v in dev_params] if dev_pred else []
    if scope.tenant_id:
        clauses.extend(('snapshot_scope_device.tenant_id = ?', 'snapshot_scope_site.tenant_id = ?'))
        params.extend((scope.tenant_id, scope.tenant_id))
    return (
        """EXISTS (SELECT 1 FROM devices snapshot_scope_device
            LEFT JOIN physical_assets snapshot_scope_asset ON snapshot_scope_asset.id = snapshot_scope_device.asset_id
            LEFT JOIN sites snapshot_scope_site ON (
                snapshot_scope_site.id = COALESCE(NULLIF(snapshot_scope_asset.site_id, ''), NULLIF(snapshot_scope_device.site_id, ''), NULLIF(snapshot_scope_device.site, ''))
                OR (COALESCE(snapshot_scope_asset.site_id, '') = '' AND COALESCE(snapshot_scope_device.site_id, '') = ''
                    AND (snapshot_scope_site.site_code = snapshot_scope_device.site OR (
                        snapshot_scope_site.site_name = snapshot_scope_device.site
                        AND NOT EXISTS (SELECT 1 FROM sites dup WHERE dup.site_name = snapshot_scope_device.site AND dup.id <> snapshot_scope_site.id)))))
            WHERE snapshot_scope_device.id = cs.device_id AND """ + (' AND '.join(clauses) if clauses else '1 = 1') + ')',
        params,
    )
def _load_and_read_snapshot(snap_id: str, user) -> tuple[dict, str]:
    with _db() as conn:
        scope_filter, scope_params = _snapshot_scope_filter(conn, user)
        sql = 'SELECT cs.* FROM config_snapshots cs WHERE cs.id = ?' + (f' AND ({scope_filter})' if scope_filter else '')
        row = conn.execute(sql, tuple([snap_id, *scope_params])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Snapshot not found')
    try:
        return row, read_snapshot_content(row, strict_storage_errors=True)
    except StorageNotFound as exc:
        raise HTTPException(status_code=404, detail='Snapshot object not found') from exc
    except StorageError as exc:
        raise HTTPException(status_code=503, detail='Snapshot storage unavailable') from exc
def _storage_columns(stored, *, status: str = 'READY', error: str = '') -> tuple:
    return (
        stored.backend, getattr(stored, 'storage_config_id', None), stored.bucket or '',
        stored.object_key, stored.version_id or '', int(stored.size or 0), stored.sha256 or '',
        stored.content_type or CONFIG_CONTENT_TYPE, status, error[:2000], _utc_now_iso(),
    )
def _storage_error_columns(snapshot_id: str, ts: datetime, content: str, config_type: str, *, vendor: str = '', hostname: str = '', trigger: str = '', service=None) -> tuple:
    service = service or build_storage_service(purpose='config_backup')
    encrypted = service.name != 's3'
    spool = write_config_spool(snapshot_id, content, config_type, encrypted=encrypted)
    rel_key = object_key_for_snapshot(snapshot_id, ts, config_type, vendor=vendor, hostname=hostname, trigger=trigger, encrypted=encrypted)
    return (
        service.name, getattr(service, 'storage_config_id', None), service.bucket if service.name == 's3' else '',
        service.full_key(rel_key), '', spool.stat().st_size, '', CONFIG_CONTENT_TYPE, 'ERROR',
        'storage upload failed', _utc_now_iso(), str(spool),
    )
def _insert_snapshot_row(*, snap_id: str, device_id: str, hostname: str, vendor: str, ts: datetime, trigger: str, author: str, tag: str, size: int, metadata: dict, storage_fields: tuple, task_id: str = '', policy_id: str | None = None, config_type: str | None = None, has_unsaved: int | None = None, unsaved_summary: str | None = None) -> None:
    cols = 'id, device_id, hostname, vendor, timestamp, trigger, author, tag, file_path, size, raw_hash, normalized_hash, line_count, section_count, integrity_status, lifecycle_status, normalizer_version, collected_at, task_id'
    vals: list = [snap_id, device_id, hostname, vendor, ts.isoformat(), trigger, author, tag, '', size, metadata['raw_hash'], metadata['normalized_hash'], metadata['line_count'], metadata['section_count'], metadata['integrity_status'], metadata['lifecycle_status'], metadata['normalizer_version'], ts.isoformat(), task_id]
    if policy_id is not None:
        cols += ', policy_id, config_type, has_unsaved_changes, unsaved_diff_summary'
        vals.extend((policy_id, config_type, has_unsaved, unsaved_summary))
    cols += ', storage_backend, storage_config_id, storage_bucket, object_key, object_version_id, object_size, object_sha256, content_type, storage_status, storage_error, storage_updated_at, storage_spool_path'
    vals.extend(storage_fields)
    with _db() as conn:
        conn.execute(f"INSERT INTO config_snapshots ({cols}) VALUES ({','.join('?' for _ in vals)})", tuple(vals))
        conn.commit()
def _store_snapshot_with_spool(snap_id: str, ts: datetime, content: str, config_type: str, *, vendor: str, hostname: str, trigger: str, log_prefix: str) -> tuple:
    service = None
    try:
        service = build_storage_service(purpose='config_backup')
        stored = put_snapshot_content(snapshot_id=snap_id, timestamp=ts, content=content, config_type=config_type, vendor=vendor, hostname=hostname, trigger=trigger, service=service)
        return _storage_columns(stored) + ('',)
    except Exception as exc:
        logger.error("%s for %s: %s", log_prefix, hostname, type(exc).__name__)
        return _storage_error_columns(snap_id, ts, content, config_type, vendor=vendor, hostname=hostname, trigger=trigger, service=service)
def _create_backup_run(run_id: str, *, trigger: str, author: str, devices: list, eligible_ids: set[str], policy_id: str = '', policy_snapshot: str = '') -> dict[str, str]:
    now, device_rows = _utc_now_iso(), {}
    with _db() as conn:
        conn.execute(
            "INSERT INTO config_backup_runs (id, trigger, author, status, started_at, total_devices, success_count, failed_count, skipped_count, policy_id, policy_snapshot, created_at) VALUES (?, ?, ?, 'running', ?, ?, 0, 0, ?, ?, ?, ?)",
            (run_id, trigger, author, now, len(devices), len(devices) - len(eligible_ids), policy_id, policy_snapshot, now),
        )
        for device in devices:
            did, rid = str(device['id']), f"run-device-{uuid.uuid4().hex[:16]}"
            eligible = did in eligible_ids
            conn.execute(
                "INSERT INTO config_backup_run_devices (id, run_id, device_id, hostname, ip_address, platform, status, reason, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, run_id, did, device['hostname'] or '', device['ip_address'] or '', device['platform'] or '', 'pending' if eligible else 'skipped', '' if eligible else 'not_eligible', now),
            )
            device_rows[did] = rid
        conn.commit()
    return device_rows
def _record_backup_run_device(row_id: str, *, result: dict, finished_at: str, duration_ms: int) -> None:
    with _db() as conn:
        conn.execute("UPDATE config_backup_run_devices SET status = ?, reason = ?, detail = ?, snapshot_id = ?, finished_at = ?, duration_ms = ? WHERE id = ?", (result.get('status') or 'unknown', result.get('reason') or '', result.get('detail') or '', result.get('snapshot_id') or None, finished_at, duration_ms, row_id))
        conn.commit()
def _finish_backup_run(run_id: str, *, error_message: str = '') -> None:
    with _db() as conn:
        counts = conn.execute(f"SELECT COUNT(*) AS total, {_status_counts_sql('config_backup_run_devices')} FROM config_backup_run_devices WHERE run_id = ?", (run_id,)).fetchone()
        failed_count = int(counts['failed_count'] or 0)
        conn.execute(
            "UPDATE config_backup_runs SET status = ?, finished_at = ?, total_devices = ?, success_count = ?, failed_count = ?, skipped_count = ?, error_message = ? WHERE id = ?",
            ('completed' if failed_count == 0 else 'partial', _utc_now_iso(), int(counts['total'] or 0), int(counts['success_count'] or 0), failed_count, int(counts['skipped_count'] or 0), error_message, run_id),
        )
        conn.commit()
def _sync_backup_failure_alerts(run_id: str) -> None:
    with _db() as conn:
        affected = [str(r['device_id']) for r in conn.execute("SELECT DISTINCT device_id FROM config_backup_run_devices WHERE run_id = ? AND device_id IS NOT NULL AND status IN ('success', 'failed')", (run_id,)).fetchall() if r['device_id']]
        if not affected:
            return
        ph = ','.join('?' for _ in affected)
        latest_rows = conn.execute(
            f"""SELECT device_id, status, hostname, ip_address, reason, run_id FROM (
                    SELECT rd.device_id, rd.status, rd.hostname, rd.ip_address, rd.reason, r.id AS run_id,
                           ROW_NUMBER() OVER (PARTITION BY rd.device_id ORDER BY COALESCE(rd.finished_at, r.finished_at, r.started_at) DESC, r.started_at DESC, rd.id DESC) AS result_order
                    FROM config_backup_run_devices rd JOIN config_backup_runs r ON r.id = rd.run_id
                    WHERE rd.device_id IN ({ph}) AND rd.status IN ('success', 'failed') AND r.finished_at IS NOT NULL
                ) latest WHERE result_order = 1""",
            tuple(affected),
        ).fetchall()
    from services.background_monitor_service import set_alert_state
    rule = {'id': 'config_backup_failure', 'for_duration_seconds': 0, 'recovery_threshold': 1, 'recovery_duration_seconds': 0}
    for row in latest_rows:
        if not (did := str(row['device_id'] or '')):
            continue
        hostname, ip = str(row['hostname'] or row['ip_address'] or did), str(row['ip_address'] or '')
        failed = str(row['status'] or '').casefold() == 'failed'
        title = f"{'配置备份失败' if failed else '配置备份恢复'}：{hostname}"
        msg = (f'设备 {hostname}（{ip or "未知 IP"}）最近一次配置备份失败。批次 ID：{row["run_id"]}；原因：{row["reason"] or "备份失败"}。请查看自动化执行历史中的批次详情。'
               if failed else f'设备 {hostname}（{ip or "未知 IP"}）最近一次配置备份已成功，此前的备份失败告警已恢复。')
        try:
            set_alert_state(dedupe_key=f'config_backup_failure:{did}', is_active=failed, severity='warning', title=title, message=msg, device_id=did, ip_address=ip, status='active' if failed else 'resolved', rule=rule, source='config_backup')
        except Exception:
            logger.exception('[Scheduled Backup] Could not update failure alert for device %s (run %s)', did, run_id)
def _site_summary_item(row) -> dict:
    return {'site': row['site'] or 'Unassigned', **{k: int(row[k] or 0) for k in ('total', 'success', 'failed', 'skipped', 'unknown')}}
def _site_summary_rows(conn, where_sql: str, params: tuple, *, group_by_run: bool = False) -> list:
    prefix = 'rd.run_id, ' if group_by_run else ''
    return conn.execute(
        f"SELECT {prefix}{_SITE_EXPR_SQL} AS site, COUNT(*) AS total, {_status_counts_sql('rd', include_unknown=True)} "
        f"{_RUN_DEVICE_FROM} LEFT JOIN sites s ON {_SITE_JOIN_SQL} WHERE {where_sql} GROUP BY {prefix}{_SITE_EXPR_SQL} ORDER BY {prefix}site",
        params,
    ).fetchall()

@router.get('/configs/devices-with-backups')
def list_devices_with_backups(
    search: str = Query(default='', description='Search hostname or IP'),
    site_id: str = Query(default='', description='Filter by site'),
    asset_type: str = Query(default='', description='Filter by asset type'),
    device_category: str = Query(default='', description='Filter by device category'),
    device_role: str = Query(default='', description='Filter by device role'),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=10, ge=1, le=100),
    user=require_role('Viewer'),
):
    from services.config_backup_command_service import CONFIG_BACKUP_DEFAULT_PLATFORM_TOKENS, CONFIG_BACKUP_DEFAULT_VENDOR_TOKENS, is_config_backup_candidate
    vendor_sql = ' OR '.join("LOWER(COALESCE(d.vendor,'')) LIKE ?" for _ in CONFIG_BACKUP_DEFAULT_VENDOR_TOKENS)
    plat_sql = ' OR '.join("LOWER(COALESCE(d.platform,'')) LIKE ?" for _ in CONFIG_BACKUP_DEFAULT_PLATFORM_TOKENS)
    params: list = [*(f"{t}%" for t in CONFIG_BACKUP_DEFAULT_VENDOR_TOKENS), *(f"{t}%" for t in CONFIG_BACKUP_DEFAULT_PLATFORM_TOKENS)]
    where_sql = f"WHERE ((({vendor_sql}) OR (LOWER(TRIM(COALESCE(d.vendor,''))) IN ('', 'other') AND ({plat_sql}))) OR ({_PUBLISHED_BACKUP_ACTION_SQL})) AND {_NON_SERVER_ASSET_SQL}"
    if site_id:
        expr = "COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '')"
        where_sql += f" AND {expr} = ''" if site_id == 'unassigned' else f" AND {expr} = ?"
        if site_id != 'unassigned':
            params.append(site_id)
    for val, expr in ((asset_type, "COALESCE(NULLIF(pa.asset_type, ''), 'network_device')"), (device_category, "COALESCE(NULLIF(pa.device_category, ''), NULLIF(d.device_category, ''), 'other')"), (device_role, "COALESCE(NULLIF(pa.device_role, ''), NULLIF(d.role, ''), 'unassigned')")):
        if val:
            where_sql += f" AND {expr} = ?"
            params.append(val)
    if search and search.strip():
        fuzzy = f"%{search.strip().lower()}%"
        where_sql += " AND (LOWER(d.hostname) LIKE ? OR LOWER(COALESCE(d.ip_address, '')) LIKE ? OR LOWER(COALESCE(s.site_name, '')) LIKE ?)"
        params.extend([fuzzy, fuzzy, fuzzy])
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        if scope_sql:
            where_sql += f" AND ({scope_sql})"
            params.extend(scope_params)
        all_rows = conn.execute(f"""
            SELECT d.id, d.hostname, d.ip_address, d.platform, d.vendor, d.platform_profile_id, d.status, {_CANDIDATE_PROFILE_SQL},
                   COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '') AS site_id,
                   COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), NULLIF(d.site, ''), 'Unassigned site') AS site_name,
                   COALESCE(NULLIF(s.site_code, ''), '') AS site_code,
                   COALESCE(NULLIF(pa.device_category, ''), NULLIF(d.device_category, ''), 'other') AS device_category,
                   COALESCE(NULLIF(pa.device_role, ''), NULLIF(d.role, ''), 'unassigned') AS device_role,
                   COUNT(cs.id) AS backup_count, MAX(cs.timestamp) AS latest_backup
            FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id
            LEFT JOIN sites s ON (s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, '')) OR (COALESCE(d.site_id, '') = '' AND (s.site_code = d.site OR s.site_name = d.site)))
            LEFT JOIN platform_profiles bp ON bp.id = d.platform_profile_id LEFT JOIN config_snapshots cs ON cs.device_id = d.id
            {where_sql}
            GROUP BY d.id, d.hostname, d.ip_address, d.platform, d.vendor, d.platform_profile_id, d.status,
                     bp.vendor, bp.platform_code, bp.parser_platform, s.site_name, s.site_code, pa.site_id,
                     pa.asset_type, pa.device_category, pa.device_role, d.device_category, d.role
            ORDER BY CASE WHEN COUNT(cs.id) > 0 THEN 0 ELSE 1 END, COALESCE(MAX(cs.timestamp), '') DESC, d.hostname
        """, tuple(params)).fetchall()
    eligible = [d for d in (dict(r) for r in all_rows) if _is_candidate(d, is_config_backup_candidate)]
    keys = ("id", "hostname", "ip_address", "platform", "status", "site_id", "site_name", "site_code", "asset_type", "device_category", "device_role", "backup_count", "latest_backup")
    offset = (page - 1) * page_size
    return {'items': [{k: i[k] for k in keys} for i in eligible[offset:offset + page_size]], 'total': len(eligible), 'page': page, 'page_size': page_size, 'tree': _build_device_scope_tree(eligible)}

@router.get('/configs/snapshots')
def list_snapshots(device_id: str = None, hostname: str = None, ip_address: str = None, config_type: str = Query(default=None, description="Filter by config_type: running | startup"), q: str = None, user=require_role('Viewer')):
    _require_live_config_basic_access(allow_automation=True)
    where, params = [], []
    if device_id:
        where.append('cs.device_id = ?')
        params.append(device_id)
    if config_type and (ct := config_type.strip().lower()) and ct != 'all':
        where.append('cs.config_type = ?')
        params.append(ct)
    for val, expr in ((hostname, 'LOWER(cs.hostname) LIKE ?'), (ip_address, "LOWER(COALESCE(d.ip_address, '')) LIKE ?")):
        if val and val.strip():
            where.append(expr)
            params.append(f"%{val.strip().lower()}%")
    if q and q.strip():
        fuzzy = f"%{q.strip().lower()}%"
        where.append("(LOWER(cs.hostname) LIKE ? OR LOWER(COALESCE(d.ip_address, '')) LIKE ?)")
        params.extend([fuzzy, fuzzy])
    with _db() as conn:
        scope_filter, scope_params = _snapshot_scope_filter(conn, user)
        if scope_filter:
            where.append(scope_filter)
            params.extend(scope_params)
        sql = 'SELECT cs.*, d.ip_address FROM config_snapshots cs LEFT JOIN devices d ON d.id = cs.device_id' + (f" WHERE {' AND '.join(where)}" if where else '') + ' ORDER BY cs.timestamp DESC'
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

@router.get('/configs/devices/{device_id}/snapshots')
def list_device_snapshots_for_diff(device_id: str, user=require_role('Viewer')):
    """List config snapshots for a device under config_basic (no drift/automation dependency)."""
    _require_live_config_basic_access(allow_automation=True)
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        dev_where = 'd.id = ?' + (f' AND {scope_sql}' if scope_sql else '')
        if not conn.execute(f'SELECT d.id FROM devices d WHERE {dev_where}', tuple([device_id, *scope_params])).fetchone():
            raise HTTPException(status_code=404, detail='Device not found')
        rows = conn.execute('''
            SELECT cs.id, cs.device_id, cs.hostname, cs.vendor, cs.timestamp, cs.trigger, cs.author,
                   cs.tag, cs.size, cs.integrity_status, cs.validation_status,
                   cs.validation_message, cs.config_type, cs.collection_source,
                   cs.collection_task_id, cs.change_ticket_id, cs.line_count,
                   CASE WHEN cb.snapshot_id IS NOT NULL THEN 1 ELSE 0 END AS is_baseline
            FROM config_snapshots cs
            LEFT JOIN config_baselines cb
              ON cb.snapshot_id = cs.id
             AND cb.device_id = cs.device_id
             AND cb.config_type = 'running'
            WHERE cs.device_id = ?
            ORDER BY cs.timestamp DESC
        ''', (device_id,)).fetchall()
    return [dict(r) for r in rows]

@router.get('/configs/diff')
def diff_snapshots(
    left_id: str = Query(..., min_length=1),
    right_id: str = Query(..., min_length=1),
    mode: str = Query(default='normalized'),
    user=require_role('Viewer'),
):
    """Read-only snapshot diff under config_basic with role-based redaction."""
    _require_live_config_basic_access(allow_automation=True)
    norm_mode = str(mode or 'normalized').strip().lower()
    if norm_mode not in ('normalized', 'raw'):
        raise HTTPException(status_code=422, detail='mode must be normalized or raw')
    if left_id == right_id:
        raise HTTPException(status_code=422, detail='Cannot diff a snapshot against itself')
    left_row, left_raw = _load_and_read_snapshot(left_id, user)
    right_row, right_raw = _load_and_read_snapshot(right_id, user)
    redacted = not _is_admin(user)
    left_text = _normalize_config_content(left_raw) if norm_mode == 'normalized' else (_redact_config_text(left_raw) if redacted else left_raw)
    right_text = _normalize_config_content(right_raw) if norm_mode == 'normalized' else (_redact_config_text(right_raw) if redacted else right_raw)
    diff_lines = list(difflib.unified_diff(
        left_text.splitlines(),
        right_text.splitlines(),
        fromfile=f"{left_row['hostname']}:{left_row['id']}",
        tofile=f"{right_row['hostname']}:{right_row['id']}",
        lineterm='',
    ))
    added = sum(1 for line in diff_lines if line.startswith('+') and not line.startswith('+++'))
    removed = sum(1 for line in diff_lines if line.startswith('-') and not line.startswith('---'))
    def _meta(row):
        return {
            'id': row['id'], 'device_id': row['device_id'], 'hostname': row['hostname'],
            'vendor': row['vendor'] or '', 'timestamp': row['timestamp'], 'trigger': row['trigger'] or '',
            'config_type': row.get('config_type') if isinstance(row, dict) else (row['config_type'] if 'config_type' in row.keys() else 'running'),
        }
    return {
        'left': _meta(left_row), 'right': _meta(right_row), 'mode': norm_mode,
        'redacted': redacted, 'read_only': True,
        'added_lines': added, 'removed_lines': removed, 'lines': diff_lines,
    }

@router.get('/configs/latest-backups')
def list_latest_backups(search: str = Query(default='', description='Search hostname or IP'), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    params, filter_sql = [], ''
    if search and search.strip():
        fuzzy = f"%{search.strip().lower()}%"
        filter_sql = " AND (LOWER(d.hostname) LIKE ? OR LOWER(COALESCE(d.ip_address, '')) LIKE ?)"
        params.extend([fuzzy, fuzzy])
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        if scope_sql:
            filter_sql += f" AND ({scope_sql})"
            params.extend(scope_params)
        total = conn.execute(f'SELECT COUNT(*) FROM devices d WHERE 1=1 {filter_sql}', tuple(params)).fetchone()[0]
        rows = conn.execute(
            f"""SELECT d.id AS device_id, d.hostname, d.vendor, d.ip_address, d.status AS device_status, d.platform,
                       cs.id AS snapshot_id, cs.timestamp, cs.size, cs.trigger, cs.raw_hash, cs.normalized_hash,
                       cs.line_count, cs.section_count, cs.integrity_status, cs.lifecycle_status, cs.storage_backend,
                       cs.storage_bucket, cs.object_key, cs.object_size, cs.object_sha256, cs.content_type, cs.storage_status
                FROM devices d LEFT JOIN (SELECT cs1.* FROM config_snapshots cs1 {_LATEST_SNAP_JOIN.format(cs='cs1', alias='cs2')}) cs ON d.id = cs.device_id
                WHERE 1=1 {filter_sql} ORDER BY CASE WHEN cs.timestamp IS NULL THEN 1 ELSE 0 END, cs.timestamp DESC, d.hostname ASC LIMIT ? OFFSET ?""",
            tuple([*params, page_size, (page - 1) * page_size]),
        ).fetchall()
    items = [{
        'id': r['snapshot_id'] or '', 'device_id': r['device_id'], 'hostname': r['hostname'],
        'ip_address': r['ip_address'] or '', 'vendor': r['vendor'] or '', 'platform': r['platform'] or '',
        'device_status': r['device_status'] or 'unknown', 'trigger': r['trigger'] or '',
        'timestamp': r['timestamp'] or '', 'size': r['size'] or 0, 'raw_hash': r['raw_hash'] or '',
        'normalized_hash': r['normalized_hash'] or '', 'line_count': r['line_count'] or 0,
        'section_count': r['section_count'] or 0, 'integrity_status': r['integrity_status'] or 'unknown',
        'lifecycle_status': r['lifecycle_status'] or 'stored_raw', 'storage_backend': r['storage_backend'] or 'local',
        'storage_bucket': r['storage_bucket'] or '', 'object_key': r['object_key'] or '',
        'object_size': r['object_size'] or 0, 'object_sha256': r['object_sha256'] or '',
        'content_type': r['content_type'] or CONFIG_CONTENT_TYPE, 'storage_status': r['storage_status'] or 'LEGACY',
    } for r in rows]
    return {'items': items, 'total': total, 'page': page, 'page_size': page_size}
def _parse_filter_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, '%Y-%m-%d')
    except ValueError as exc:
        raise HTTPException(status_code=400, detail='date must use YYYY-MM-DD') from exc
    if parsed.strftime('%Y-%m-%d') != value:
        raise HTTPException(status_code=400, detail='date must use YYYY-MM-DD')
    if parsed.date() > datetime.now(timezone.utc).date():
        raise HTTPException(status_code=400, detail='backup date cannot be in the future')
    return parsed

def _run_device_scope_sql(conn, user) -> tuple[str, list[str]]:
    if not isinstance(user, dict):
        return '1 = 0', []
    if user.get('role') == 'Administrator':
        return '', []
    scope = allowed_resource_scope(conn, user, 'asset', 'view')
    dev_pred, dev_params = device_scope_predicate(scope, device_alias='d')
    clauses: list[str] = []
    params: list[str] = []
    if dev_pred:
        clauses.append(dev_pred)
        params.extend(str(v) for v in dev_params)
    if scope.tenant_id:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
        params.append(str(scope.tenant_id))
    return ' AND '.join(clauses), params

@router.get('/configs/backup-runs')
def list_backup_runs(
    device_id: str = Query(default=''),
    date: str = Query(default='', description='Filter batches by start date (YYYY-MM-DD)'),
    start_date: str = Query(default='', description='Inclusive start date (YYYY-MM-DD)'),
    end_date: str = Query(default='', description='Inclusive end date (YYYY-MM-DD)'),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
    user=require_role('Viewer'),
):
    where, params = [], []
    if device_id.strip():
        where.append("EXISTS (SELECT 1 FROM config_backup_run_devices rd WHERE rd.run_id = r.id AND rd.device_id = ?)")
        params.append(device_id.strip())
    start_f, end_f = start_date.strip() or date.strip(), end_date.strip() or date.strip()
    start_dt, end_dt = _parse_filter_date(start_f), _parse_filter_date(end_f)
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=400, detail='start_date must be before or equal to end_date')
    if start_f:
        where.append("r.started_at >= ?")
        params.append(start_f)
    if end_dt:
        where.append("r.started_at < ?")
        params.append((end_dt + timedelta(days=1)).strftime('%Y-%m-%d'))
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        if scope_sql:
            where.append(f"EXISTS (SELECT 1 {_RUN_DEVICE_FROM} WHERE rd.run_id = r.id AND {_NON_SERVER_ASSET_SQL} AND {scope_sql})")
            params.extend(scope_params)
        where_sql = f" WHERE {' AND '.join(where)}" if where else ''
        total = conn.execute(f"SELECT COUNT(*) AS c FROM config_backup_runs r{where_sql}", tuple(params)).fetchone()['c']
        rows = conn.execute(f"SELECT r.id, r.trigger, r.author, r.status, r.started_at, r.finished_at, r.total_devices, r.success_count, r.failed_count, r.skipped_count, r.policy_id, r.policy_snapshot, r.error_message FROM config_backup_runs r{where_sql} ORDER BY r.started_at DESC LIMIT ? OFFSET ?", tuple([*params, page_size, (page - 1) * page_size])).fetchall()
        run_ids = [r['id'] for r in rows]
        site_map: dict[str, list[dict]] = {rid: [] for rid in run_ids}
        counts_map: dict[str, dict[str, int]] = {}
        if run_ids:
            ph, rt = ','.join('?' for _ in run_ids), tuple(run_ids)
            ns = _NON_SERVER_ASSET_SQL
            scope_clause = f" AND {scope_sql}" if scope_sql else ''
            agg_params = (*rt, *scope_params) if scope_sql else rt
            for cr in conn.execute(f"SELECT rd.run_id, COUNT(*) AS ledger_total, SUM(CASE WHEN {ns} THEN 1 ELSE 0 END) AS total_devices, SUM(CASE WHEN {ns} AND rd.status = 'success' THEN 1 ELSE 0 END) AS success_count, SUM(CASE WHEN {ns} AND rd.status = 'failed' THEN 1 ELSE 0 END) AS failed_count, SUM(CASE WHEN {ns} AND rd.status = 'skipped' THEN 1 ELSE 0 END) AS skipped_count {_RUN_DEVICE_FROM} WHERE rd.run_id IN ({ph}){scope_clause} GROUP BY rd.run_id", agg_params).fetchall():
                if int(cr['ledger_total'] or 0) > 0:
                    counts_map[cr['run_id']] = {k: int(cr[k] or 0) for k in _RUN_COUNT_KEYS}
            for sr in _site_summary_rows(conn, f"rd.run_id IN ({ph}) AND {ns}{scope_clause}", agg_params, group_by_run=True):
                site_map[sr['run_id']].append(_site_summary_item(sr))
    return {'items': [{**dict(r), **counts_map.get(r['id'], {}), 'site_summary': site_map.get(r['id'], [])} for r in rows], 'total': total, 'page': page, 'page_size': page_size}

@router.get('/configs/backup-runs/{run_id}')
def get_backup_run(run_id: str, site: str = Query(default=''), status: str = Query(default='all'), search: str = Query(default=''), page: int = Query(default=1, ge=1), page_size: int = Query(default=25, ge=1, le=100), user=require_role('Viewer')):
    with _db() as conn:
        run = conn.execute('SELECT * FROM config_backup_runs WHERE id = ?', (run_id,)).fetchone()
        if not run:
            raise HTTPException(status_code=404, detail='Backup run not found')
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        if scope_sql:
            visible_rows = int(conn.execute(f"SELECT COUNT(*) AS c {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND {_NON_SERVER_ASSET_SQL} AND {scope_sql}", tuple([run_id, *scope_params])).fetchone()['c'] or 0)
            if visible_rows == 0:
                raise HTTPException(status_code=404, detail='Backup run not found')
        run_payload = {k: v for k, v in dict(run).items() if k not in _RUN_DROP_FIELDS}
        scope_clause = f" AND {scope_sql}" if scope_sql else ''
        run_scope_params = tuple([run_id, *scope_params]) if scope_sql else (run_id,)
        if int(conn.execute('SELECT COUNT(*) AS total FROM config_backup_run_devices WHERE run_id = ?', (run_id,)).fetchone()['total'] or 0) > 0:
            rc = conn.execute(f"SELECT COUNT(*) AS total_devices, {_status_counts_sql('rd')} {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND {_NON_SERVER_ASSET_SQL}{scope_clause}", run_scope_params).fetchone()
            run_payload.update({k: int(rc[k] or 0) for k in _RUN_COUNT_KEYS})
        where, params = ['rd.run_id = ?', _NON_SERVER_ASSET_SQL], [run_id]
        if scope_sql:
            where.append(scope_sql)
            params.extend(scope_params)
        if (req_site := site.strip()) and req_site.lower() not in ('all', '*'):
            where.append(f'{_SITE_EXPR_SQL} = ?')
            params.append(req_site)
        norm_st = status.strip().lower()
        if norm_st in ('success', 'failed', 'skipped'):
            where.append('rd.status = ?')
            params.append(norm_st)
        elif norm_st in ('unknown', 'abnormal', 'attention'):
            where.append("(rd.status IS NULL OR rd.status NOT IN ('success', 'failed', 'skipped'))" if norm_st == 'unknown' else "(rd.status = 'failed' OR rd.status IS NULL OR rd.status NOT IN ('success', 'failed', 'skipped'))")
        if search.strip():
            term = f"%{search.strip()}%"
            where.append('(rd.hostname LIKE ? OR rd.ip_address LIKE ? OR rd.platform LIKE ?)')
            params.extend([term, term, term])
        base_from, where_sql = f"{_RUN_DEVICE_FROM} LEFT JOIN sites s ON {_SITE_JOIN_SQL}", ' AND '.join(where)
        total = conn.execute(f"SELECT COUNT(*) AS c {base_from} WHERE {where_sql}", tuple(params)).fetchone()['c']
        devices = conn.execute(f"SELECT rd.id, rd.device_id, rd.hostname, rd.ip_address, rd.platform, rd.status, reason, detail, snapshot_id, started_at, finished_at, duration_ms, {_SITE_EXPR_SQL} AS site {base_from} WHERE {where_sql} ORDER BY {_SITE_EXPR_SQL}, rd.hostname, rd.ip_address LIMIT ? OFFSET ?", tuple([*params, page_size, (page - 1) * page_size])).fetchall()
        run_payload['site_summary'] = [_site_summary_item(r) for r in _site_summary_rows(conn, f"rd.run_id = ? AND {_NON_SERVER_ASSET_SQL}{scope_clause}", run_scope_params)]
    return {'run': run_payload, 'devices': [dict(r) for r in devices], 'total': int(total or 0), 'page': page, 'page_size': page_size}

@router.post('/configs/snapshots', status_code=201)
def create_snapshot(body: SnapshotCreate, user=require_role('Operator')):
    _require_live_config_basic_access(allow_automation=True)
    actor_name = str(user.get('username') or body.author or 'unknown')
    actor_role = str(user.get('role') or 'Operator')
    if user.get('role') != 'Administrator':
        with _db() as conn:
            scope_sql, scope_params = _device_edit_scope_sql(conn, user, alias='d')
            if scope_sql:
                row = conn.execute(f"SELECT d.id FROM devices d WHERE d.id = ? AND ({scope_sql})", tuple([body.device_id, *scope_params])).fetchone()
                if not row:
                    raise HTTPException(status_code=403, detail='Device is outside your authorized scope')
    ts, snap_id, size = _utc_now(), f"snap-{uuid.uuid4().hex[:12]}", len(body.content.encode('utf-8'))
    metadata = _config_snapshot_metadata(body.content)
    if metadata['integrity_status'] != 'verified':
        raise HTTPException(status_code=422, detail={'message': '配置内容未通过完整性校验，未创建有效版本', 'reason': metadata['truncation_reason']})
    service = None
    try:
        service = build_storage_service(purpose='config_backup')
        stored = put_snapshot_content(snapshot_id=snap_id, timestamp=ts, content=body.content, config_type='running', vendor=body.vendor, hostname=body.hostname, trigger=body.trigger, service=service)
    except Exception as exc:
        logger.error("[Storage] Config snapshot %s upload failed: %s", snap_id, type(exc).__name__)
        try:
            _insert_snapshot_row(snap_id=snap_id, device_id=body.device_id, hostname=body.hostname, vendor=body.vendor, ts=ts, trigger=body.trigger, author=actor_name, tag=body.tag or '', size=size, metadata=metadata, storage_fields=_storage_error_columns(snap_id, ts, body.content, 'running', vendor=body.vendor, hostname=body.hostname, trigger=body.trigger, service=service))
        except Exception as spool_exc:
            logger.error("[Storage] Could not persist config snapshot spool %s: %s", snap_id, type(spool_exc).__name__)
        raise HTTPException(status_code=503, detail={'message': '配置内容已校验，但对象存储不可用，未创建有效版本', 'code': 'CONFIG_SNAPSHOT_STORAGE_ERROR'}) from exc
    try:
        _insert_snapshot_row(snap_id=snap_id, device_id=body.device_id, hostname=body.hostname, vendor=body.vendor, ts=ts, trigger=body.trigger, author=actor_name, tag=body.tag or '', size=size, metadata=metadata, storage_fields=_storage_columns(stored) + ('',))
    except Exception:
        try:
            if service is not None and stored.object_key:
                service.delete(stored.object_key)
        except Exception as cleanup_exc:
            logger.warning("[Storage] Failed to clean up orphan snapshot object %s: %s", stored.object_key, type(cleanup_exc).__name__)
        raise
    log_audit_event(event_type='CONFIG_SNAPSHOT_CREATE', category='change_control', severity='low', status='success', summary=f"Created config snapshot for {body.hostname}", actor_username=actor_name, actor_role=actor_role, target_type='config_snapshot', target_id=snap_id, target_name=body.hostname, device_id=body.device_id, snapshot_id=snap_id, details={'trigger': body.trigger, 'vendor': body.vendor, 'size': size, **metadata})
    return {
        'id': snap_id, 'device_id': body.device_id, 'hostname': body.hostname, 'vendor': body.vendor,
        'timestamp': ts.isoformat(), 'trigger': body.trigger, 'author': actor_name, 'tag': body.tag,
        'file_path': '', 'storage_backend': stored.backend, 'storage_config_id': getattr(stored, 'storage_config_id', '') or '',
        'storage_bucket': stored.bucket or '', 'object_key': stored.object_key, 'object_version_id': stored.version_id or '',
        'object_size': stored.size, 'object_sha256': stored.sha256 or '', 'content_type': stored.content_type or CONFIG_CONTENT_TYPE,
        'storage_status': 'READY', 'storage_spool_path': '', 'size': size, **metadata,
    }

@router.get('/configs/snapshots/{snap_id}/content')
def get_snapshot_content(snap_id: str, user=require_role('Viewer')):
    _require_live_config_basic_access(allow_automation=True)
    row, content = _load_and_read_snapshot(snap_id, user)
    meta, stored_hash = _config_snapshot_metadata(content), row['raw_hash'] or ''
    integrity = 'verified' if content and stored_hash and meta['raw_hash'] == stored_hash else ('legacy_unverified' if content and not stored_hash else 'hash_mismatch')
    redacted = not _is_admin(user)
    safe_content = _redact_config_text(content) if redacted else content
    return {
        'id': snap_id, 'content': safe_content, 'redacted': redacted, 'hostname': row['hostname'], 'vendor': row['vendor'] or '',
        'timestamp': row['timestamp'], 'trigger': row['trigger'] or '', 'device_id': row['device_id'],
        'size': row['size'] or 0, 'raw_hash': stored_hash, 'normalized_hash': row['normalized_hash'] or '',
        'line_count': row['line_count'] or meta['line_count'], 'section_count': row['section_count'] or meta['section_count'],
        'integrity_status': integrity, 'lifecycle_status': row['lifecycle_status'] or 'stored_raw',
        'normalizer_version': row['normalizer_version'] or '', 'storage_backend': row['storage_backend'] or 'local',
        'storage_config_id': row['storage_config_id'] or '', 'storage_bucket': row['storage_bucket'] or '',
        'object_key': row['object_key'] or '', 'storage_status': row['storage_status'] or 'LEGACY',
        'object_size': row['object_size'] or 0, 'object_sha256': row['object_sha256'] or '',
        'content_type': row['content_type'] or CONFIG_CONTENT_TYPE,
    }

@router.get('/configs/snapshots/{snap_id}/download')
def download_snapshot(snap_id: str, user=require_role('Viewer')):
    policy_rev = _require_live_config_basic_access(allow_automation=True)
    row, content = _load_and_read_snapshot(snap_id, user)
    redacted = not _is_admin(user)
    output_content = _redact_config_text(content) if redacted else content
    ts_str = row['timestamp'].replace(':', '').replace('-', '').replace('T', '_').split('.')[0]
    safe_host = re.sub(r'[^A-Za-z0-9._-]+', '_', str(row['hostname'] or 'config')).strip('._') or 'config'
    log_audit_event(
        event_type='CONFIG_SNAPSHOT_DOWNLOAD',
        category='data_access',
        severity='low',
        status='success',
        summary=f"Downloaded config snapshot for {row['hostname']}",
        actor_username=str(user.get('username') or 'unknown'),
        actor_role=str(user.get('role') or 'Viewer'),
        target_type='config_snapshot',
        target_id=snap_id,
        target_name=row['hostname'],
        device_id=row['device_id'],
        snapshot_id=snap_id,
        details={'redacted': redacted, 'policy_revision': policy_rev, 'size': len(output_content.encode('utf-8'))},
    )
    return Response(content=output_content, media_type='text/plain', headers={'Content-Disposition': f'attachment; filename="{safe_host}_{ts_str}.cfg"'})

@router.delete('/configs/snapshots/{snap_id}')
def delete_snapshot(snap_id: str, user=require_role('Administrator')):
    with _db() as conn:
        scope_filter, scope_params = _snapshot_scope_filter(conn, user)
        sql = 'SELECT cs.* FROM config_snapshots cs WHERE cs.id = ?' + (f' AND ({scope_filter})' if scope_filter else '')
        row = conn.execute(sql, tuple([snap_id, *scope_params])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Snapshot not found')
        try:
            delete_snapshot_object(row)
        except Exception as exc:
            logger.error("[Storage] Config snapshot %s delete failed: %s", snap_id, type(exc).__name__)
            raise HTTPException(status_code=503, detail='对象存储删除失败，未删除快照元数据') from exc
        conn.execute('DELETE FROM config_snapshots WHERE id = ?', (snap_id,))
        conn.commit()
    actor_name = str(user.get('username') or 'unknown')
    actor_role = str(user.get('role') or 'Administrator')
    log_audit_event(event_type='CONFIG_SNAPSHOT_DELETE', category='change_control', severity='medium', status='success', summary=f"Deleted config snapshot for {row['hostname']}", actor_username=actor_name, actor_role=actor_role, target_type='config_snapshot', target_id=snap_id, target_name=row['hostname'], device_id=row['device_id'], snapshot_id=snap_id)
    return {'ok': True}

@router.get('/configs/backup-failures-summary')
def get_backup_failures_summary(site_id: str = Query(default='all'), user=require_role('Viewer')):
    with _db() as conn:
        enforce_resource_scope(user, 'asset', 'view', conn=conn)
        scope, now = allowed_resource_scope(conn, user, 'asset', 'view'), _utc_now()
        where, params = ["rd.status = 'failed'", "r.started_at >= ?", _NON_SERVER_ASSET_SQL], [(now - timedelta(hours=24)).isoformat()]
        dev_filter, dev_params = device_scope_predicate(scope, device_alias='d')
        if dev_filter:
            where.append(dev_filter)
            params.extend(dev_params)
        if scope.tenant_id:
            where.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
            params.append(scope.tenant_id)
        req_site = str(site_id or 'all').strip() or 'all'
        if req_site.lower() != 'all':
            site = enforce_device_site_scope(conn, user, req_site, 'view', 'asset')
            where.append("(COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) = ? OR (COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) IS NULL AND d.site IN (?, ?)))")
            params.extend((req_site, str(site.get('site_name') or ''), str(site.get('site_code') or '')))
        row = conn.execute(f"SELECT r.id AS run_id, r.started_at, COUNT(DISTINCT rd.device_id) AS failed_devices FROM config_backup_run_devices rd JOIN config_backup_runs r ON r.id = rd.run_id JOIN devices d ON d.id = rd.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE {' AND '.join(where)} GROUP BY r.id, r.started_at ORDER BY r.started_at DESC LIMIT 1", tuple(params)).fetchone()
    return {'status': 'ready', 'failed_devices': int(row['failed_devices'] or 0) if row else 0, 'run_id': str(row['run_id']) if row else None, 'run_started_at': str(row['started_at']) if row else None, 'window_hours': 24, 'as_of': now.isoformat(), 'scope': {'site_id': req_site, 'kind': 'site' if req_site.lower() != 'all' else 'all_authorized_sites'}}

@router.get('/configs/backup-stats')
def get_backup_stats(user=require_role('Viewer')):
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    cs_from, ns = "FROM config_snapshots cs LEFT JOIN devices d ON d.id = cs.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id", _NON_SERVER_ASSET_SQL
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        sc = f" AND (d.id IS NOT NULL AND ({scope_sql}))" if scope_sql else ''
        dev_sc = f" AND ({scope_sql})" if scope_sql else ''
        today_snap = conn.execute(f"SELECT COUNT(*) AS total, SUM(CASE WHEN cs.trigger = 'scheduled' THEN 1 ELSE 0 END) AS scheduled, SUM(CASE WHEN cs.trigger = 'manual' THEN 1 ELSE 0 END) AS manual {cs_from} WHERE cs.timestamp >= ? AND {ns}{sc}", (today_start, *scope_params)).fetchone()
        today_run = conn.execute(f"SELECT COUNT(*) AS total, {_status_counts_sql('rd')}, SUM(CASE WHEN r.trigger = 'scheduled' THEN 1 ELSE 0 END) AS scheduled_count, SUM(CASE WHEN r.trigger = 'manual' THEN 1 ELSE 0 END) AS manual_count {_RUN_DEVICE_FROM} JOIN config_backup_runs r ON r.id = rd.run_id WHERE r.started_at >= ? AND {ns}{sc}", (today_start, *scope_params)).fetchone()
        daily_map: dict = {}
        for r in conn.execute(f"SELECT DATE(cs.timestamp) AS day, cs.trigger, COUNT(*) AS cnt {cs_from} WHERE cs.timestamp >= ? AND {ns}{sc} GROUP BY DATE(cs.timestamp), cs.trigger ORDER BY day", ((now - timedelta(days=7)).isoformat(), *scope_params)).fetchall():
            entry = daily_map.setdefault(r['day'], {'date': r['day'], 'scheduled': 0, 'manual': 0, 'total': 0})
            entry[r['trigger']] = entry.get(r['trigger'], 0) + r['cnt']
            entry['total'] += r['cnt']
        online_ids = conn.execute(f"SELECT d.id FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE d.status = 'online' AND {ns}{dev_sc}", tuple(scope_params)).fetchall()
        today_backed = {r['device_id'] for r in conn.execute(f"SELECT DISTINCT cs.device_id {cs_from} WHERE cs.timestamp >= ? AND {ns}{sc}", (today_start, *scope_params)).fetchall()}
        totals = conn.execute(f"SELECT COUNT(*) AS snaps, COUNT(DISTINCT cs.device_id) AS devs, COALESCE(SUM(cs.size), 0) AS bytes {cs_from} WHERE {ns}{sc}", tuple(scope_params)).fetchone()
        devices = conn.execute(f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.status FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE {ns}{dev_sc}", tuple(scope_params)).fetchall()
        agg_map = {r['device_id']: (r['cnt'] or 0, r['latest']) for r in conn.execute(f"SELECT cs.device_id, COUNT(*) AS cnt, MAX(cs.timestamp) AS latest {cs_from} WHERE {ns}{sc} GROUP BY cs.device_id", tuple(scope_params)).fetchall()}
        last_trig = {r['device_id']: r['trigger'] for r in conn.execute(f"SELECT cs.device_id, cs.trigger {cs_from} INNER JOIN (SELECT cs_l.device_id, MAX(cs_l.timestamp) AS max_ts FROM config_snapshots cs_l LEFT JOIN devices d_l ON d_l.id = cs_l.device_id LEFT JOIN physical_assets pa_l ON pa_l.id = d_l.asset_id WHERE LOWER(COALESCE(NULLIF(TRIM(pa_l.asset_type), ''), 'network_device')) NOT IN ('server', 'host', 'physical_server') GROUP BY cs_l.device_id) m ON m.device_id = cs.device_id AND m.max_ts = cs.timestamp WHERE {ns}{sc}", tuple(scope_params)).fetchall()}
        recent = conn.execute(f"SELECT cs.id, cs.device_id, cs.hostname, cs.vendor, cs.timestamp, cs.trigger, cs.author, cs.tag, cs.size {cs_from} WHERE {ns}{sc} ORDER BY cs.timestamp DESC LIMIT 20", tuple(scope_params)).fetchall()
    has_ledger = int(today_run['total'] or 0) > 0
    t_tot, t_sched, t_man = (int(today_snap[k] or 0) for k in ('total', 'scheduled', 'manual'))
    return {'success': True, 'data': {
        'today': {
            'total': int(today_run['total'] or t_tot) if has_ledger else t_tot,
            'scheduled': int(today_run['scheduled_count'] or 0) if has_ledger else t_sched,
            'manual': int(today_run['manual_count'] or 0) if has_ledger else t_man,
            'success': int(today_run['success_count'] or 0) if has_ledger else t_tot,
            'failed': int(today_run['failed_count'] or 0) if has_ledger else 0,
            'skipped': int(today_run['skipped_count'] or 0) if has_ledger else 0,
            'unobserved': 0 if has_ledger else sum(1 for r in online_ids if r['id'] not in today_backed),
        },
        'daily_history': sorted(daily_map.values(), key=lambda x: x['date']),
        'total_snapshots': totals['snaps'], 'total_devices_backed': totals['devs'], 'storage_bytes': totals['bytes'] or 0,
        'device_stats': [{'id': d['id'], 'hostname': d['hostname'], 'ip_address': d['ip_address'], 'platform': d['platform'], 'status': d['status'], 'backup_count': agg_map.get(d['id'], (0, None))[0], 'latest_backup': agg_map.get(d['id'], (0, None))[1], 'last_trigger': last_trig.get(d['id'])} for d in devices],
        'recent_backups': [dict(r) for r in recent],
    }}

@router.get('/configs/search')
def search_configs(q: str = '', limit: int = 50, user=require_role('Viewer')):
    _require_live_config_basic_access(allow_automation=True)
    if not q or len(q.strip()) < 2:
        return []
    query = q.strip().lower()
    redacted = not _is_admin(user)
    with _db() as conn:
        scope_filter, scope_params = _snapshot_scope_filter(conn, user)
        scope_where = f' WHERE {scope_filter}' if scope_filter else ''
        device_map = {d['id']: dict(d) for d in conn.execute('SELECT id, hostname, ip_address, platform FROM devices').fetchall()}
        latest_snaps = conn.execute(
            f"SELECT cs.* FROM config_snapshots cs {_LATEST_SNAP_JOIN.format(cs='cs', alias='latest')}{scope_where} ORDER BY cs.timestamp DESC",
            tuple(scope_params),
        ).fetchall()
    results, files_read = [], 0
    for snap in (dict(s) for s in latest_snaps):
        if files_read >= 200 or len(results) >= limit:
            break
        files_read += 1
        try:
            content = read_snapshot_content(snap)
        except StorageError:
            content = ''
        if not content:
            continue
        lines = content.split('\n')
        def _fmt(raw_line: str) -> str:
            return redact_config_line(raw_line) if redacted else raw_line
        matches = [
            {'line': i + 1, 'content': _fmt(line), 'context': [{'line': j + 1, 'content': _fmt(lines[j])} for j in range(max(0, i - 1), min(len(lines), i + 2))]}
            for i, line in enumerate(lines)
            if query in line.lower()
        ]
        if not matches:
            continue
        dev = device_map.get(snap['device_id'], {})
        results.append({'device_id': snap['device_id'], 'hostname': snap.get('hostname') or dev.get('hostname', ''), 'ip_address': dev.get('ip_address', ''), 'platform': dev.get('platform', ''), 'vendor': snap.get('vendor', ''), 'snapshot_id': snap['id'], 'snapshot_time': snap.get('timestamp', ''), 'redacted': redacted, 'total_matches': len(matches), 'matches': matches[:30]})
    return sorted(results, key=lambda x: x['total_matches'], reverse=True)[:limit]
def _get_global_var_json(key: str, default: dict) -> dict:
    with _db() as conn:
        row = conn.execute("SELECT value FROM global_vars WHERE key = ?", (key,)).fetchone()
        return json.loads(row['value']) if row else default.copy()
def _save_global_var_json(key: str, cfg: dict) -> None:
    with _db() as conn:
        conn.execute("INSERT INTO global_vars (id, key, value) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(uuid.uuid4()), key, json.dumps(cfg)))
        conn.commit()
def _get_schedule_from_db() -> dict:
    return _get_global_var_json(SCHEDULE_KEY, DEFAULT_SCHEDULE)

@router.get('/configs/schedule')
def get_schedule():
    _require_live_automation_access(write=False)
    cfg = _get_schedule_from_db()
    cfg.setdefault('cron', _cron_from_cfg(cfg))
    return cfg

@router.put('/configs/schedule')
def update_schedule(body: ScheduleUpdate, _user=require_role('Administrator')):
    _require_live_automation_access(write=True)
    cron_expr = body.cron.strip()
    try:
        from croniter import croniter
        if not croniter.is_valid(cron_expr):
            raise ValueError()
        CronTrigger.from_crontab(cron_expr)
    except Exception:
        raise HTTPException(status_code=400, detail=f"Invalid cron expression: {cron_expr}")
    cfg = {'enabled': body.enabled, 'cron': cron_expr}
    _save_global_var_json(SCHEDULE_KEY, cfg)
    reschedule_backup(cfg)
    return cfg

@router.post('/configs/run-now')
async def trigger_backup_now(user=require_role('Administrator')):
    _require_live_automation_access(write=True)
    run_id = uuid.uuid4().hex
    asyncio.create_task(run_scheduled_backup(run_id=run_id, author=str(user.get('username') or 'admin'), trigger='scheduled'))
    return {'status': 'started', 'run_id': run_id, 'message': 'Config backup triggered. Poll /configs/run-now/{run_id}/progress for status.'}

@router.post('/configs/backup-runs/{run_id}/retry-failed')
async def retry_backup_run_failed(run_id: str, user=require_role('Administrator')):
    _require_live_automation_access(write=True)
    with _db() as conn:
        if not conn.execute('SELECT id FROM config_backup_runs WHERE id = ?', (run_id,)).fetchone():
            raise HTTPException(status_code=404, detail='Backup run not found')
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        scope_clause = f" AND {scope_sql}" if scope_sql else ''
        rows = conn.execute(
            f"SELECT DISTINCT rd.device_id {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND rd.device_id IS NOT NULL AND {_NON_SERVER_ASSET_SQL} AND (rd.status = 'failed' OR rd.status IS NULL OR rd.status NOT IN ('success', 'skipped')){scope_clause}",
            tuple([run_id, *scope_params]),
        ).fetchall()
    retry_ids = [str(r['device_id']) for r in rows if r['device_id']]
    if not retry_ids:
        raise HTTPException(status_code=400, detail='No failed or unknown devices to retry in this batch')
    new_run_id = uuid.uuid4().hex
    asyncio.create_task(run_scheduled_backup(run_id=new_run_id, author=str(user.get('username') or 'admin'), device_ids=retry_ids, trigger='retry'))
    return {'status': 'started', 'run_id': new_run_id, 'device_count': len(retry_ids)}

@router.get('/configs/run-now/{run_id}/progress')
def get_backup_progress(run_id: str, user=require_role('Viewer')):
    _require_live_automation_access(write=False)
    if not (entry := _backup_runs.get(run_id)):
        raise HTTPException(status_code=404, detail='Run not found or already expired')
    if not _is_admin(user):
        with _db() as conn:
            scope_sql, scope_params = _run_device_scope_sql(conn, user)
            if scope_sql:
                visible = int(conn.execute(
                    f"SELECT COUNT(*) AS c {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND {_NON_SERVER_ASSET_SQL} AND ({scope_sql})",
                    tuple([run_id, *scope_params]),
                ).fetchone()['c'] or 0)
                if visible == 0:
                    raise HTTPException(status_code=404, detail='Run not found or already expired')
    return entry

@router.get('/configs/schedule/preview')
def preview_schedule(n: int = Query(default=10, ge=1, le=50), user=require_role('Viewer')):
    _require_live_automation_access(write=False)
    from croniter import croniter
    from services.config_backup_command_service import is_config_backup_candidate
    cfg = _get_schedule_from_db()
    cron_expr, enabled = _cron_from_cfg(cfg), cfg.get('enabled', True)
    upcoming = [cron.get_next(datetime).isoformat() for _ in range(n)] if (enabled and (cron := croniter(cron_expr, datetime.now(timezone.utc)))) else []
    with _db() as conn:
        scope_sql, scope_params = _run_device_scope_sql(conn, user)
        scope_clause = f" AND ({scope_sql})" if scope_sql else ''
        rows = conn.execute(
            f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.vendor, d.status, d.platform_profile_id, {_CANDIDATE_PROFILE_SQL} FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN platform_profiles bp ON bp.id = d.platform_profile_id WHERE d.status = 'online'{scope_clause}",
            tuple(scope_params),
        ).fetchall()
    devices = [{k: item[k] for k in ('id', 'hostname', 'ip_address', 'platform', 'status')} for item in (dict(r) for r in rows) if (item.get('ip_address') or '') not in MOCK_IPS and _is_candidate(item, is_config_backup_candidate)]
    return {'enabled': enabled, 'cron': cron_expr, 'upcoming': upcoming, 'devices': devices, 'device_count': len(devices)}
def _get_retention_from_db() -> dict:
    raw = _get_global_var_json(RETENTION_KEY, DEFAULT_RETENTION)
    return {'max_days': min(3650, max(1, int(raw.get('max_days', 90)))), 'max_per_device': min(5000, max(1, int(raw.get('max_per_device', 30))))}

@router.get('/configs/retention')
def get_retention():
    _require_live_automation_access(write=False)
    return _get_retention_from_db()

@router.put('/configs/retention')
def update_retention(body: RetentionUpdate, _user=require_role('Administrator')):
    _require_live_automation_access(write=True)
    cfg = {'max_days': body.max_days, 'max_per_device': body.max_per_device}
    _save_global_var_json(RETENTION_KEY, cfg)
    return cfg
def _delete_snapshot_rows(conn, rows) -> int:
    deleted_ids: list[str] = []
    for s in rows:
        try:
            delete_snapshot_object(s)
            deleted_ids.append(str(s['id']))
        except Exception as exc:
            logger.warning("[Storage] Retention delete failed for snapshot %s: %s", s['id'], type(exc).__name__)
    if deleted_ids:
        conn.execute(f"DELETE FROM config_snapshots WHERE id IN ({','.join('?' * len(deleted_ids))})", deleted_ids)
    return len(deleted_ids)
def _cleanup_expired_snapshots(*, policy_id: str = '', max_days: int | None = None, max_per_device: int | None = None):
    if max_days is None or max_per_device is None:
        retention = _get_retention_from_db()
        max_days, max_per_device = max_days or retention.get('max_days', 90), max_per_device or retention.get('max_per_device', 30)
    max_days, max_per_device = max(1, int(max_days)), max(1, int(max_per_device))
    p_clause, p_args = (' AND policy_id = ?', (policy_id,)) if policy_id else ('', ())
    deleted = 0
    with _db() as conn:
        cutoff = (_utc_now() - timedelta(days=max_days)).isoformat()
        deleted += _delete_snapshot_rows(conn, conn.execute(f'SELECT * FROM config_snapshots WHERE timestamp < ?{p_clause}', (cutoff, *p_args)).fetchall())
        for d in conn.execute(f'SELECT DISTINCT device_id FROM config_snapshots WHERE 1 = 1{p_clause}', p_args).fetchall():
            deleted += _delete_snapshot_rows(conn, conn.execute(f'SELECT * FROM config_snapshots WHERE device_id = ?{p_clause} ORDER BY timestamp DESC LIMIT 1000 OFFSET ?', (d['device_id'], *p_args, max_per_device)).fetchall())
        conn.commit()
    if deleted:
        logger.info("[Retention Cleanup] Removed %d expired snapshots for policy=%s", deleted, policy_id or 'legacy-global')
def reschedule_backup_policies(*, restore_missing: bool = False) -> bool:
    if not restore_missing:
        for job in scheduler.get_jobs():
            if job.id == 'daily_backup' or job.id.startswith('config_backup_policy:'):
                scheduler.remove_job(job.id)
    allowed, reason, policy_rev = _automation_access_allowed(write=False)
    if not allowed:
        logger.warning("[Scheduler] Skipped registering config backup policies (reason=%s, policy_revision=%s)", reason, policy_rev)
        return False
    with _db() as conn:
        policies = config_backup_policy_service.list_enabled_policies(conn)
    complete = True
    for policy in policies:
        try:
            job_id = f"config_backup_policy:{policy['id']}"
            if restore_missing and scheduler.get_job(job_id) is not None:
                continue
            wrapped = synchronized_scheduler_job(
                job_id,
                expire_seconds=max(300, int(policy.get('timeout_seconds') or 60) * 10),
            )(run_scheduled_backup)
            scheduler.add_job(
                wrapped,
                CronTrigger.from_crontab(policy['cron_expr'], timezone=policy.get('timezone') or 'Asia/Shanghai'),
                kwargs={'policy_id': policy['id']},
                id=job_id,
                name=f"Config Backup · {policy['name']}",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
        except Exception:
            complete = False
            logger.exception("[Scheduler] Could not register config backup policy %s", policy.get('id'))
    return complete
def reschedule_backup(cfg: dict):
    allowed, reason, policy_rev = _automation_access_allowed(write=False)
    if not allowed:
        logger.warning("[Scheduler] Skipped backup schedule sync (reason=%s, policy_revision=%s)", reason, policy_rev)
        reschedule_backup_policies()
        return
    cron_expr = str(cfg.get('cron') or '').strip() or _cron_from_cfg(cfg)
    with _db() as conn:
        config_backup_policy_service.sync_default_policy_from_legacy(conn, enabled=bool(cfg.get('enabled', True)), cron_expr=cron_expr)
    reschedule_backup_policies()
def _looks_like_backup_error(raw: str) -> bool:
    low = (raw or '').lower()
    return not low.strip() or any(m in low for m in ('[mock ', '% invalid input', '% permission denied', '% authorization failed', 'bash: ', 'command not found'))
def _vendor_from_platform(platform: str, fallback: str) -> str:
    low = platform.lower()
    return next((name for tokens, name in _VENDOR_TOKENS if any(t in low for t in tokens)), fallback or 'Other')
def _cleanup_orphan_storage_fields(storage_fields: tuple) -> None:
    try:
        delete_snapshot_object({
            'storage_backend': storage_fields[0],
            'storage_config_id': storage_fields[1],
            'storage_bucket': storage_fields[2],
            'object_key': storage_fields[3],
            'storage_status': storage_fields[8],
            'storage_spool_path': storage_fields[11] if len(storage_fields) > 11 else '',
        })
    except Exception as cleanup_exc:
        logger.warning("[Storage] Could not clean up orphan snapshot object %s: %s", storage_fields[3], type(cleanup_exc).__name__)

def _persist_backup_snapshots(device: dict, output: str, startup_output: str, metadata: dict, *, vendor: str, run_trigger: str, run_author: str, persisted_run_id: str, policy_id: str, collect_startup: bool) -> tuple[str, str | None, int, str, tuple]:
    ts, snap_id = _utc_now(), f"snap-{uuid.uuid4().hex[:12]}"
    storage_fields = _store_snapshot_with_spool(snap_id, ts, output, 'running', vendor=vendor, hostname=device['hostname'], trigger=run_trigger, log_prefix="[Scheduled Backup] Storage failed")
    has_unsaved, unsaved_summary, startup_snap_id = 0, '', None
    if collect_startup and startup_output and not _looks_like_backup_error(startup_output) and not startup_output.startswith('% '):
        try:
            st_meta = _config_snapshot_metadata(startup_output)
            if st_meta['integrity_status'] == 'verified':
                has_unsaved = int(metadata['normalized_hash'] != st_meta['normalized_hash'])
                unsaved_summary = f"未保存运行配置差异 (运行 {metadata['line_count']} 行 vs 启动 {st_meta['line_count']} 行)" if has_unsaved else "运行配置与启动配置一致"
                startup_snap_id = f"snap-{uuid.uuid4().hex[:12]}"
                st_fields = _store_snapshot_with_spool(startup_snap_id, ts, startup_output, 'startup', vendor=vendor, hostname=device['hostname'], trigger=run_trigger, log_prefix="[Scheduled Backup] Startup storage failed")
                try:
                    _insert_snapshot_row(snap_id=startup_snap_id, device_id=device['id'], hostname=device['hostname'], vendor=vendor, ts=ts, trigger=run_trigger, author=run_author, tag='', size=len(startup_output.encode('utf-8')), metadata=st_meta, storage_fields=st_fields, task_id=persisted_run_id, policy_id=policy_id, config_type='startup', has_unsaved=has_unsaved, unsaved_summary=unsaved_summary)
                except Exception:
                    _cleanup_orphan_storage_fields(st_fields)
                    raise
        except Exception as st_err:
            logger.warning("[Scheduled Backup] Startup config process error for %s: %s", device['hostname'], st_err)
    try:
        _insert_snapshot_row(snap_id=snap_id, device_id=device['id'], hostname=device['hostname'], vendor=vendor, ts=ts, trigger=run_trigger, author=run_author, tag='', size=len(output.encode('utf-8')), metadata=metadata, storage_fields=storage_fields, task_id=persisted_run_id, policy_id=policy_id, config_type='running', has_unsaved=has_unsaved, unsaved_summary=unsaved_summary)
    except Exception:
        _cleanup_orphan_storage_fields(storage_fields)
        raise
    return snap_id, startup_snap_id, has_unsaved, unsaved_summary, storage_fields
async def run_scheduled_backup(run_id: str | None = None, policy_id: str | None = None, author: str | None = None, device_ids: list[str] | None = None, trigger: str | None = None):
    from core.api_security import RuntimeIntegrityError, ensure_protected_runtime_integrity
    try:
        await ensure_protected_runtime_integrity()
    except RuntimeIntegrityError:
        allowed_run, access_reason_run, policy_rev_run = False, "runtime_integrity_unavailable", 0
    else:
        allowed_run, access_reason_run, policy_rev_run = _automation_access_allowed(write=False)
    if not allowed_run:
        logger.warning("[Scheduled Backup] Paused policy=%s (reason=%s, policy_revision=%s)", policy_id or 'legacy-all', access_reason_run, policy_rev_run)
        if run_id:
            _backup_runs[run_id] = {'run_id': run_id, 'total': 0, 'skipped': 0, 'done': 0, 'success': 0, 'failed': 0, 'finished': True, 'finished_at': _time.time(), 'paused': True, 'reason': access_reason_run, 'policy_revision': policy_rev_run, 'devices': [], 'started_at': _time.time()}
        return {'status': 'paused', 'reason': access_reason_run, 'policy_revision': policy_rev_run, 'success': 0, 'failed': 0, 'skipped': 0}
    from core.platform_utils import normalize_device_platform
    from services.automation_service import AutomationService
    from services.config_backup_command_service import get_config_backup_platform, get_default_config_backup_commands, is_compatible_published_config_action, is_config_backup_candidate, is_network_device_for_config_backup
    from services.vault_service import resolve_device_credentials
    persisted_run_id, run_trigger, run_author, start_time = run_id or f"run-{uuid.uuid4().hex[:12]}", trigger or ('manual' if run_id else 'scheduled'), author or ('admin' if run_id else 'system'), _time.time()
    target_ids = [str(did).strip() for did in (device_ids or []) if str(did).strip()]
    with _db() as conn:
        policy = config_backup_policy_service.get_policy(conn, policy_id) if policy_id else None
        if policy_id and not policy:
            return logger.error("[Scheduled Backup] Policy %s no longer exists", policy_id)
        # Removing a cron job cannot cancel a callback already queued in APScheduler.
        # Explicit "run now" requests still use the existing manual execution contract.
        if policy and not run_id and not policy.get('enabled', True):
            return {'status': 'paused', 'reason': 'policy_disabled', 'policy_revision': policy_rev_run,
                    'success': 0, 'failed': 0, 'skipped': 0}
        if target_ids:
            ph = ','.join('?' for _ in target_ids)
            device_rows = conn.execute(f"SELECT d.id, d.asset_id, d.hostname, d.ip_address, d.platform, d.vendor, d.role, d.site, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AS site_id, d.tenant_id, d.status, d.connection_method, d.platform_profile_id, {_CANDIDATE_PROFILE_SQL}, d.config_backup_enabled, d.ssh_algorithm_profile, d.username, d.password, d.normal_username, d.normal_password, d.admin_username, d.admin_password, d.enable_password, d.credential_id, d.admin_credential_id, d.credential_source, d.vault_path, d.management_port FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN platform_profiles bp ON bp.id = d.platform_profile_id WHERE d.status = 'online' AND d.id IN ({ph})", tuple(target_ids)).fetchall()
        else:
            device_rows = conn.execute(f"SELECT d.id, d.asset_id, d.hostname, d.ip_address, d.platform, d.vendor, d.role, d.site, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AS site_id, d.tenant_id, d.status, d.connection_method, d.platform_profile_id, {_CANDIDATE_PROFILE_SQL}, d.config_backup_enabled, d.ssh_algorithm_profile, d.username, d.password, d.normal_username, d.normal_password, d.admin_username, d.admin_password, d.enable_password, d.credential_id, d.admin_credential_id, d.credential_source, d.vault_path, d.management_port FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN platform_profiles bp ON bp.id = d.platform_profile_id WHERE d.status = 'online'").fetchall()
        devices = config_backup_policy_service.filter_devices_by_scope(conn, device_rows, policy.get('scope')) if policy else [dict(r) for r in device_rows]
    p = policy or {}
    run_concurrency, run_retry_count, run_timeout = int(p.get('concurrency') or BACKUP_CONCURRENCY), int(p.get('retry_count') or 0), max(60, int(p.get('timeout_seconds') or 60))
    ssh_opts = {**{k: run_timeout for k in ('conn_timeout', 'timeout', 'banner_timeout', 'auth_timeout', 'blocking_timeout', 'read_timeout', 'command_read_timeout')}, 'session_timeout': max(120, run_timeout)}
    change_only = bool(p.get('change_only', False))
    collect_startup = bool(p.get('collect_startup_config')) or ('startup' in p.get('config_types', []))
    logger.info("[Scheduled Backup] Starting policy=%s targets=%d concurrency=%d", policy_id or 'legacy-all', len(devices), run_concurrency)
    network_devices, eligible, skipped_count = [], [], 0
    for dev in devices:
        candidate = _is_candidate(dev, is_config_backup_candidate)
        if not (bool(dev.get('asset_id')) and str(dev.get('asset_type') or '').strip().lower() == 'network_device') and not is_network_device_for_config_backup(dev.get('vendor'), dev.get('platform'), dev.get('asset_type')) and not candidate:
            continue
        network_devices.append(dev)
        if (dev['ip_address'] or '') in MOCK_IPS or not candidate:
            skipped_count += 1
            logger.info("[Scheduled Backup] [SKIP] %s (%s)", dev['hostname'], 'mock IP, skipped' if (dev['ip_address'] or '') in MOCK_IPS else 'no verified default command or published backup action')
            continue
        eligible.append(dev)
    run_device_rows: dict[str, str] = {}
    try:
        run_device_rows = _create_backup_run(persisted_run_id, trigger=run_trigger, author=run_author, devices=network_devices, eligible_ids={str(d['id']) for d in eligible}, policy_id=policy_id or '', policy_snapshot=json.dumps({'policy_id': policy_id or '', 'policy_name': p.get('name', 'Legacy all devices'), 'scope': p.get('scope', {}), 'cron_expr': p.get('cron_expr', ''), 'timezone': p.get('timezone', ''), 'change_only': change_only, 'concurrency': run_concurrency, 'retry_count': run_retry_count, 'timeout_seconds': run_timeout, 'platform_scope': 'network_devices'}, ensure_ascii=False))
    except Exception:
        logger.exception("[Scheduled Backup] Could not persist backup run %s", persisted_run_id)
    if run_id:
        _backup_runs[run_id] = {'run_id': run_id, 'total': len(eligible), 'skipped': skipped_count, 'done': 0, 'success': 0, 'failed': 0, 'finished': False, 'finished_at': None, 'devices': [], 'started_at': _time.time()}
    success_count = failed_count = 0
    sem = asyncio.Semaphore(run_concurrency)
    async def _run_profile_action(d: dict, action_code: str) -> dict:
        from services.platform_registry_service import execute_platform_action
        res = await asyncio.to_thread(execute_platform_action, str(d['id']), action_code, user={'id': f"config-backup:{d['id']}", 'username': 'config-backup', 'role': 'Administrator', 'tenant_id': d.get('tenant_id') or ''}, connection_options=ssh_opts, include_raw_output=True)
        return {'success': bool(res.get('success')), 'output': str(res.get('raw_output') or ''), 'error': res.get('error') or res.get('error_code')}
    async def _backup_one(device) -> dict:
        nonlocal success_count, failed_count
        allowed, access_reason, _policy_rev = _automation_access_allowed(device, write=False)
        if not allowed:
            return {'hostname': device['hostname'], 'status': 'skipped', 'reason': '授权未启用' if access_reason in ('license_revoked', 'license_check_failed') else '协议不允许', 'detail': access_reason}
        plat = normalize_device_platform(device.get('vendor'), device.get('platform'))
        default_cmds = get_default_config_backup_commands(device.get('vendor'), plat)
        use_profile = not default_cmds and is_compatible_published_config_action(device.get('vendor'), device.get('platform'), device.get('backup_profile_vendor'), device.get('backup_profile_platform_code'), device.get('backup_profile_parser_platform'), has_published_profile_action=bool(device.get('has_published_backup_action')))
        if default_cmds:
            plat = get_config_backup_platform(device.get('vendor'), plat)
        if not default_cmds and not use_profile:
            failed_count += 1
            return {'hostname': device['hostname'], 'status': 'failed', 'reason': '厂商未适配', 'detail': '该厂商尚无默认配置备份命令，请先补充经过核实的命令映射。'}
        d = {**dict(device), 'platform': plat, **ssh_opts}
        creds = resolve_device_credentials(d)
        user_val, pass_val = creds.get('admin_username') or creds.get('username') or '', creds.get('admin_password') or creds.get('password') or ''
        if not user_val or not pass_val:
            failed_count += 1
            logger.error("[Scheduled Backup] [X] %s: no usable credentials", device['hostname'])
            return {'hostname': device['hostname'], 'status': 'failed', 'reason': '缺失凭证', 'detail': '未配置可用凭证，请在资产中绑定登录账号。'}
        d.update({'username': user_val, 'password': pass_val, 'enable_password': creds.get('enable_password') or ''})
        cmds = [(default_cmds or {}).get('get_running_config', ''), *(([(default_cmds or {}).get('get_startup_config', '')]) if collect_startup else [])]
        output = startup_output = ''
        results = None
        async with sem:
            for attempt in range(run_retry_count + 1):
                allowed_now, reason_now, _rev_now = _automation_access_allowed(device, write=False)
                if not allowed_now:
                    return {'hostname': device['hostname'], 'status': 'skipped', 'reason': '授权已撤销' if reason_now in ('license_revoked', 'license_check_failed') else '协议不允许', 'detail': reason_now}
                try:
                    if use_profile:
                        results = [await _run_profile_action(d, 'get_running_config')]
                        if collect_startup and results[0]['success']:
                            results.append(await _run_profile_action(d, 'get_startup_config'))
                    else:
                        svc = AutomationService(driver_type='mock' if d.get('ip_address') in ('127.0.0.1', '0.0.0.0') else 'netmiko')
                        results = await asyncio.get_event_loop().run_in_executor(svc.orchestrator.executor, lambda: svc.execute_commands(d, cmds, is_config=False))
                    if results and results[0].get('success', False):
                        output = results[0].get('output') or results[0].get('stdout') or ''
                        startup_output = (results[1].get('output') or results[1].get('stdout') or '') if (collect_startup and len(results) > 1 and results[1].get('success', False)) else ''
                        if not _looks_like_backup_error(output) and not output.startswith('% '):
                            break
                    logger.warning("[Scheduled Backup] Attempt %d/%d failed for %s (resolved): %s", attempt + 1, run_retry_count + 1, device['hostname'], (results[0].get('error') or results[0].get('stderr') or 'Unknown error') if results else 'Unknown error')
                except Exception as exc:
                    logger.warning("[Scheduled Backup] Attempt %d/%d raised for %s: %s", attempt + 1, run_retry_count + 1, device['hostname'], exc)
                output = startup_output = ''
        if _looks_like_backup_error(output) or output.startswith('% '):
            failed_count += 1
            logger.error("[Scheduled Backup] [X] %s (resolved): no valid config obtained (output length=%d)", device['hostname'], len(output))
            err_str = (results[0].get('error') or results[0].get('stderr') or 'No config output') if (results and results[0]) else ('No connection could be established' if results is None else 'Unknown error')
            from drivers.ssh_compat import diagnose_ssh_failure
            from services.connection_profile import resolve_ssh_port
            reason, detail = diagnose_ssh_failure(str(err_str), device.get('ip_address', ''), port=resolve_ssh_port(d))
            return {'hostname': device['hostname'], 'status': 'failed', 'reason': reason, 'detail': detail}
        try:
            meta = _config_snapshot_metadata(output)
            if meta['integrity_status'] != 'verified':
                failed_count += 1
                return {'hostname': device['hostname'], 'status': 'failed', 'reason': '完整性校验失败', 'detail': _INTEGRITY_ERROR_DETAILS.get(meta.get('truncation_reason', ''), '配置内容未通过完整性校验')}
            if change_only:
                with _db() as conn_latest:
                    latest = conn_latest.execute("SELECT id, normalized_hash FROM config_snapshots WHERE device_id = ? AND config_type = 'running' ORDER BY timestamp DESC LIMIT 1", (device['id'],)).fetchone()
                if latest and latest['normalized_hash'] == meta['normalized_hash']:
                    success_count += 1
                    return {'hostname': device['hostname'], 'status': 'success', 'reason': '配置未变化', 'detail': '标准化配置与最近版本一致，按策略未重复保存。', 'snapshot_id': latest['id'], 'unchanged': True}
            vendor = _vendor_from_platform(plat, str(device.get('vendor') or 'Other'))
            snap_id, st_snap_id, has_unsaved, unsaved_summary, fields = _persist_backup_snapshots(device, output, startup_output, meta, vendor=vendor, run_trigger=run_trigger, run_author=run_author, persisted_run_id=persisted_run_id, policy_id=policy_id or '', collect_startup=collect_startup)
            if str(fields[8] or '').upper() == 'ERROR':
                failed_count += 1
                logger.error("[Scheduled Backup] [X] %s: storage upload failed", device['hostname'])
                return {'hostname': device['hostname'], 'status': 'failed', 'reason': '存储写入失败', 'detail': fields[9] or '对象存储不可用，快照已暂存本地等待重试', 'snapshot_id': snap_id, 'storage_status': fields[8], 'storage_error': fields[9]}
            success_count += 1
            logger.info("[Scheduled Backup] [OK] %s", device['hostname'])
            return {'hostname': device['hostname'], 'status': 'success', 'size': len(output.encode('utf-8')), 'snapshot_id': snap_id, 'startup_snapshot_id': st_snap_id, 'has_unsaved_changes': bool(has_unsaved), 'unsaved_diff_summary': unsaved_summary, 'raw_hash': meta['raw_hash'], 'normalized_hash': meta['normalized_hash'], 'integrity_status': meta['integrity_status'], 'storage_status': fields[8], 'storage_error': fields[9]}
        except Exception as exc:
            failed_count += 1
            logger.error("[Scheduled Backup] [X] %s: %s", device['hostname'], exc)
            return {'hostname': device['hostname'], 'status': 'failed', 'reason': '系统异常', 'detail': str(exc)}
    async def _run_with_progress(device):
        started = _time.perf_counter()
        result = await _backup_one(device)
        if row_id := run_device_rows.get(str(device['id'])):
            _record_backup_run_device(row_id, result=result, finished_at=_utc_now_iso(), duration_ms=round((_time.perf_counter() - started) * 1000))
        if run_id and run_id in _backup_runs:
            entry = _backup_runs[run_id]
            entry['done'] += 1
            entry['success'], entry['failed'] = success_count, failed_count
            entry['devices'].append(result)
        return result
    await asyncio.gather(*(_run_with_progress(dev) for dev in eligible))
    try:
        _finish_backup_run(persisted_run_id)
        alerts_allowed, _, _ = _automation_access_allowed(write=False)
        if alerts_allowed:
            try:
                await asyncio.to_thread(_sync_backup_failure_alerts, persisted_run_id)
            except Exception:
                logger.exception("[Scheduled Backup] Could not update failure alerts for run %s", persisted_run_id)
    except Exception:
        logger.exception("[Scheduled Backup] Could not finalize backup run %s", persisted_run_id)
    logger.info("[Scheduled Backup] Done - %d succeeded, %d failed, %d skipped. Concurrency limit: %d. Total elapsed time: %.2f seconds.", success_count, failed_count, skipped_count, run_concurrency, _time.time() - start_time)
    if run_id and run_id in _backup_runs:
        _backup_runs[run_id]['finished'], _backup_runs[run_id]['finished_at'] = True, _time.time()
        async def _expire():
            await asyncio.sleep(600)
            _backup_runs.pop(run_id, None)
        asyncio.create_task(_expire())
    if not target_ids and _automation_access_allowed(write=False)[0]:
        try:
            _cleanup_expired_snapshots(policy_id=policy_id or '', max_days=int(policy.get('retention_days', 90)) if policy else None, max_per_device=int(policy.get('max_versions_per_device', 30)) if policy else None)
        except Exception as exc:
            logger.error("[Retention Cleanup] Error: %s", exc)

_MANUAL_DEVICE_COLS = (
    "d.id, d.asset_id, d.hostname, d.ip_address, d.platform, d.vendor, d.role, d.site, d.site_id, "
    f"d.tenant_id, d.status, d.connection_method, d.platform_profile_id, {_CANDIDATE_PROFILE_SQL}, "
    "d.config_backup_enabled, d.ssh_algorithm_profile, d.username, d.password, d.normal_username, "
    "d.normal_password, d.admin_username, d.admin_password, d.enable_password, d.credential_id, "
    "d.admin_credential_id, d.credential_source, d.vault_path, d.management_port"
)

def _load_manual_backup_devices(conn, user, requested_ids: list[str]) -> list[dict]:
    scope_sql, scope_params = _device_edit_scope_sql(conn, user, alias='d')
    scope_clause = f' AND {scope_sql}' if scope_sql else ''
    base_sql = (
        f"SELECT {_MANUAL_DEVICE_COLS} FROM devices d "
        "LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
        "LEFT JOIN platform_profiles bp ON bp.id = d.platform_profile_id"
    )
    if requested_ids:
        unique_ids = list(dict.fromkeys(str(did).strip() for did in requested_ids if str(did).strip()))
        if not unique_ids:
            return []
        ph = ','.join('?' for _ in unique_ids)
        rows = conn.execute(
            f"{base_sql} WHERE d.id IN ({ph}){scope_clause}",
            tuple([*unique_ids, *scope_params]),
        ).fetchall()
        found = {str(r['id']): dict(r) for r in rows}
        if len(found) != len(unique_ids):
            raise HTTPException(status_code=404, detail='Device not found')
        return [found[did] for did in unique_ids]
    where = f"WHERE {_NON_SERVER_ASSET_SQL}{scope_clause}"
    rows = conn.execute(f"{base_sql} {where} ORDER BY d.hostname, d.id", tuple(scope_params)).fetchall()
    return [dict(r) for r in rows]

def _manual_backup_failure(device: dict, reason: str, detail: str) -> dict:
    return {
        'device_id': str(device['id']),
        'hostname': device.get('hostname') or str(device['id']),
        'status': 'failed',
        'reason': reason,
        'detail': detail,
        'snapshot_id': None,
    }

async def _execute_manual_backup_for_device(
    device: dict,
    *,
    run_id: str,
    actor_name: str,
    actor_role: str,
    trigger: str,
    collect_startup: bool,
    sem: asyncio.Semaphore,
) -> tuple[dict, dict | None]:
    from core.platform_utils import normalize_device_platform
    from services.automation_service import AutomationService
    from services.config_backup_command_service import (
        get_config_backup_platform,
        get_default_config_backup_commands,
        is_compatible_published_config_action,
    )
    from services.vault_service import resolve_device_credentials
    allowed, access_reason, policy_rev = _config_basic_access_allowed(device, write=False, allow_automation=False)
    if not allowed:
        is_lic = access_reason in ('license_revoked', 'license_check_failed')
        return _manual_backup_failure(
            device,
            '授权已撤销' if is_lic else '接入方式不支持',
            'config_basic 授权已停用或无法核验，已中止设备读取' if is_lic else f'当前配置备份仅支持 SSH/Telnet 只读接入（当前：{access_reason}）',
        ), None
    asset_type = str(device.get('asset_type') or '').strip().lower()
    if asset_type in ('server', 'host', 'physical_server'):
        return _manual_backup_failure(device, '非网络设备', '服务器资产不支持网络设备配置备份'), None
    ip_address = str(device.get('ip_address') or '').strip()
    if not ip_address:
        return _manual_backup_failure(device, '缺失接入信息', '设备未配置管理 IP 地址，无法发起只读配置备份'), None
    if ip_address in MOCK_IPS:
        return _manual_backup_failure(device, '模拟地址', '本地回环地址不支持真实配置采集'), None
    plat = normalize_device_platform(device.get('vendor'), device.get('platform'))
    default_cmds = get_default_config_backup_commands(device.get('vendor'), plat)
    use_profile = not default_cmds and is_compatible_published_config_action(
        device.get('vendor'), device.get('platform'),
        device.get('backup_profile_vendor'), device.get('backup_profile_platform_code'),
        device.get('backup_profile_parser_platform'),
        has_published_profile_action=bool(device.get('has_published_backup_action')),
    )
    if default_cmds:
        plat = get_config_backup_platform(device.get('vendor'), plat)
    if not default_cmds and not use_profile:
        return _manual_backup_failure(device, '厂商未适配', '该厂商尚无默认配置备份命令或已发布的配置采集动作'), None
    ssh_opts = {
        **{k: 60 for k in ('conn_timeout', 'timeout', 'banner_timeout', 'auth_timeout', 'blocking_timeout', 'read_timeout', 'command_read_timeout')},
        'session_timeout': 120,
    }
    d = {**dict(device), 'platform': plat, **ssh_opts}
    creds = resolve_device_credentials(d)
    user_val = creds.get('admin_username') or creds.get('username') or ''
    pass_val = creds.get('admin_password') or creds.get('password') or ''
    if not user_val or not pass_val:
        return _manual_backup_failure(device, '缺失凭证', '未配置可用登录账号或密码，请在资产中绑定凭证'), None
    d.update({'username': user_val, 'password': pass_val, 'enable_password': creds.get('enable_password') or ''})
    cmds = [(default_cmds or {}).get('get_running_config', ''), *(([(default_cmds or {}).get('get_startup_config', '')]) if collect_startup else [])]
    output = startup_output = ''
    results = None
    async with sem:
        allowed_now, reason_now, policy_rev = _config_basic_access_allowed(device, write=False, allow_automation=False)
        if not allowed_now:
            is_lic = reason_now in ('license_revoked', 'license_check_failed')
            return _manual_backup_failure(
                device,
                '授权已撤销' if is_lic else '接入方式不支持',
                'config_basic 授权已停用或无法核验，已中止设备连接' if is_lic else f'当前配置备份仅支持 SSH/Telnet 只读接入（当前：{reason_now}）',
            ), None
        try:
            if use_profile:
                from services.platform_registry_service import execute_platform_action
                res = await asyncio.to_thread(
                    execute_platform_action,
                    str(d['id']),
                    'get_running_config',
                    user={'id': f"config-backup:{d['id']}", 'username': actor_name, 'role': 'Administrator', 'tenant_id': d.get('tenant_id') or ''},
                    connection_options=ssh_opts,
                    include_raw_output=True,
                )
                results = [{'success': bool(res.get('success')), 'output': str(res.get('raw_output') or ''), 'error': res.get('error') or res.get('error_code')}]
                if collect_startup and results[0]['success']:
                    st_res = await asyncio.to_thread(
                        execute_platform_action,
                        str(d['id']),
                        'get_startup_config',
                        user={'id': f"config-backup:{d['id']}", 'username': actor_name, 'role': 'Administrator', 'tenant_id': d.get('tenant_id') or ''},
                        connection_options=ssh_opts,
                        include_raw_output=True,
                    )
                    results.append({'success': bool(st_res.get('success')), 'output': str(st_res.get('raw_output') or ''), 'error': st_res.get('error') or st_res.get('error_code')})
            else:
                svc = AutomationService(driver_type='netmiko')
                results = await asyncio.get_event_loop().run_in_executor(svc.orchestrator.executor, lambda: svc.execute_commands(d, cmds, is_config=False))
            if results and results[0].get('success', False):
                output = results[0].get('output') or results[0].get('stdout') or ''
                startup_output = (results[1].get('output') or results[1].get('stdout') or '') if (collect_startup and len(results) > 1 and results[1].get('success', False)) else ''
        except Exception as exc:
            logger.warning("[Manual Backup] Exception for %s: %s", device.get('hostname'), type(exc).__name__)
            return _manual_backup_failure(device, '连接失败', str(exc)), None
    if _looks_like_backup_error(output) or output.startswith('% '):
        err_str = (results[0].get('error') or results[0].get('stderr') or 'No config output') if (results and results[0]) else 'No connection could be established'
        from drivers.ssh_compat import diagnose_ssh_failure
        from services.connection_profile import resolve_ssh_port
        reason, detail = diagnose_ssh_failure(str(err_str), ip_address, port=resolve_ssh_port(d))
        return _manual_backup_failure(device, reason, detail), None
    meta = _config_snapshot_metadata(output)
    if meta['integrity_status'] != 'verified':
        return _manual_backup_failure(
            device,
            '完整性校验失败',
            _INTEGRITY_ERROR_DETAILS.get(meta.get('truncation_reason', ''), '配置内容未通过完整性校验，未覆盖上一有效快照'),
        ), None
    vendor = _vendor_from_platform(plat, str(device.get('vendor') or 'Other'))
    snap_id, st_snap_id, has_unsaved, unsaved_summary, fields = _persist_backup_snapshots(
        device, output, startup_output, meta,
        vendor=vendor, run_trigger=trigger, run_author=actor_name,
        persisted_run_id=run_id, policy_id='', collect_startup=collect_startup,
    )
    if str(fields[8] or '').upper() == 'ERROR':
        return {
            **_manual_backup_failure(device, '存储写入失败', fields[9] or '对象存储不可用，快照已暂存本地等待重试'),
            'snapshot_id': snap_id,
            'storage_status': fields[8],
        }, None
    redacted = actor_role != 'Administrator'
    safe_content = _redact_config_text(output) if redacted else output
    size = len(output.encode('utf-8'))
    snapshot_payload = {
        'id': snap_id, 'device_id': str(device['id']), 'hostname': device['hostname'],
        'ip_address': ip_address, 'vendor': vendor, 'timestamp': fields[10],
        'trigger': trigger, 'author': actor_name, 'tag': '', 'size': size,
        'content': safe_content, 'redacted': redacted,
        'storage_backend': fields[0], 'storage_status': fields[8], 'storage_error': fields[9],
        'startup_snapshot_id': st_snap_id, 'has_unsaved_changes': bool(has_unsaved),
        'unsaved_diff_summary': unsaved_summary, **meta,
    }
    log_audit_event(
        event_type='CONFIG_SNAPSHOT_CREATE',
        category='change_control',
        severity='low',
        status='success',
        summary=f"Manual config backup succeeded for {device['hostname']}",
        actor_username=actor_name,
        actor_role=actor_role,
        target_type='config_snapshot',
        target_id=snap_id,
        target_name=device['hostname'],
        device_id=str(device['id']),
        snapshot_id=snap_id,
        details={'trigger': trigger, 'run_id': run_id, 'policy_revision': policy_rev, 'size': size, 'raw_hash': meta['raw_hash'], 'storage_status': fields[8]},
    )
    return {
        'device_id': str(device['id']),
        'hostname': device['hostname'],
        'status': 'success',
        'reason': '',
        'detail': '',
        'size': size,
        'snapshot_id': snap_id,
        'startup_snapshot_id': st_snap_id,
        'raw_hash': meta['raw_hash'],
        'normalized_hash': meta['normalized_hash'],
        'integrity_status': meta['integrity_status'],
        'storage_status': fields[8],
    }, snapshot_payload

async def _run_manual_backup(
    *,
    devices: list[dict],
    user: dict,
    trigger: str,
    collect_startup: bool,
) -> dict:
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    actor_name = str(user.get('username') or 'unknown')
    actor_role = str(user.get('role') or 'Operator')
    run_device_rows = _create_backup_run(
        run_id,
        trigger=trigger,
        author=actor_name,
        devices=devices,
        eligible_ids={str(d['id']) for d in devices},
        policy_id='',
        policy_snapshot=json.dumps({'mode': 'config_basic_manual', 'trigger': trigger}, ensure_ascii=False),
    )
    sem = asyncio.Semaphore(max(1, min(BACKUP_CONCURRENCY, 10)))
    snapshots: dict[str, dict] = {}
    async def _run_one(device: dict) -> dict:
        started = _time.perf_counter()
        result, snap_payload = await _execute_manual_backup_for_device(
            device,
            run_id=run_id,
            actor_name=actor_name,
            actor_role=actor_role,
            trigger=trigger,
            collect_startup=collect_startup,
            sem=sem,
        )
        duration_ms = round((_time.perf_counter() - started) * 1000)
        if row_id := run_device_rows.get(str(device['id'])):
            _record_backup_run_device(row_id, result=result, finished_at=_utc_now_iso(), duration_ms=duration_ms)
        if result.get('status') == 'failed':
            log_audit_event(
                event_type='CONFIG_MANUAL_BACKUP_FAILED',
                category='change_control',
                severity='low',
                status='failure',
                summary=f"Manual config backup failed for {result.get('hostname')}",
                actor_username=actor_name,
                actor_role=actor_role,
                target_type='device',
                target_id=str(device['id']),
                target_name=result.get('hostname'),
                device_id=str(device['id']),
                details={'run_id': run_id, 'trigger': trigger, 'reason': result.get('reason') or '', 'detail': result.get('detail') or ''},
            )
        if snap_payload is not None:
            snapshots[str(device['id'])] = snap_payload
        return result
    results = list(await asyncio.gather(*(_run_one(device) for device in devices)))
    _finish_backup_run(run_id)
    success_n = sum(1 for r in results if r.get('status') == 'success')
    failed_n = sum(1 for r in results if r.get('status') == 'failed')
    skipped_n = sum(1 for r in results if r.get('status') == 'skipped')
    _backup_runs[run_id] = {
        'run_id': run_id, 'total': len(results), 'skipped': skipped_n,
        'done': len(results), 'success': success_n, 'failed': failed_n,
        'finished': True, 'finished_at': _time.time(), 'devices': results,
        'started_at': _time.time(),
    }
    async def _expire_manual():
        await asyncio.sleep(600)
        _backup_runs.pop(run_id, None)
    asyncio.create_task(_expire_manual())
    return {
        'run_id': run_id,
        'status': 'completed' if failed_n == 0 else ('partial' if success_n > 0 else 'failed'),
        'total': len(results),
        'success': success_n,
        'failed': failed_n,
        'skipped': skipped_n,
        'devices': results,
        'snapshots': snapshots,
    }

@router.post('/configs/manual-backup')
async def trigger_manual_backup(body: ManualBackupRequest, user=require_role('Operator')):
    """Manual read-only config backup under config_basic (no monitoring/automation/pam required)."""
    _require_live_config_basic_access(allow_automation=False)
    trigger = str(body.trigger or 'manual').strip().lower()
    if trigger not in _MANUAL_BACKUP_ALLOWED_TRIGGERS:
        raise HTTPException(status_code=422, detail='Manual backup trigger must be manual or retry')
    with _db() as conn:
        devices = _load_manual_backup_devices(conn, user, body.device_ids)
    return await _run_manual_backup(
        devices=devices,
        user=user,
        trigger=trigger,
        collect_startup=bool(body.collect_startup_config),
    )

@router.post('/configs/devices/{device_id}/backup')
async def backup_single_device_manual(
    device_id: str,
    body: ManualSingleBackupRequest | None = None,
    user=require_role('Operator'),
):
    """Manual read-only config backup for a single authorized device under config_basic."""
    _require_live_config_basic_access(allow_automation=False)
    req = body or ManualSingleBackupRequest()
    trigger = str(req.trigger or 'manual').strip().lower()
    if trigger not in _MANUAL_BACKUP_ALLOWED_TRIGGERS:
        raise HTTPException(status_code=422, detail='Manual backup trigger must be manual or retry')
    with _db() as conn:
        devices = _load_manual_backup_devices(conn, user, [device_id])
    device = devices[0]
    allowed, reason, _policy_rev = _config_basic_access_allowed(device, write=False, allow_automation=False)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail={
                'code': 'LICENSE_MODULE_DISABLED' if reason in ('license_revoked', 'license_check_failed') else 'DEVICE_PROTOCOL_DENIED',
                'module': 'config_basic',
                'reason': reason,
                'message': 'Device read-only backup is not permitted under current license or protocol',
            },
        )
    run = await _run_manual_backup(
        devices=[device],
        user=user,
        trigger=trigger,
        collect_startup=bool(req.collect_startup_config),
    )
    item = run['devices'][0]
    return {
        'run_id': run['run_id'],
        'device_id': device_id,
        'status': item['status'],
        'reason': item.get('reason') or '',
        'detail': item.get('detail') or '',
        'snapshot_id': item.get('snapshot_id'),
        'snapshot': run['snapshots'].get(device_id),
        'result': item,
    }

@router.post('/configs/manual-backup/{run_id}/retry-failed')
async def retry_manual_backup_failed(run_id: str, user=require_role('Operator')):
    """Retry failed devices from a previous manual backup run under config_basic."""
    _require_live_config_basic_access(allow_automation=False)
    with _db() as conn:
        if not conn.execute('SELECT id FROM config_backup_runs WHERE id = ?', (run_id,)).fetchone():
            raise HTTPException(status_code=404, detail='Backup run not found')
        scope_sql, scope_params = _device_edit_scope_sql(conn, user, alias='d')
        scope_clause = f' AND {scope_sql}' if scope_sql else ''
        if scope_sql:
            visible = int(conn.execute(f"SELECT COUNT(*) AS c {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND {_NON_SERVER_ASSET_SQL}{scope_clause}", tuple([run_id, *scope_params])).fetchone()['c'] or 0)
            if visible == 0:
                raise HTTPException(status_code=404, detail='Backup run not found')
        rows = conn.execute(
            f"SELECT DISTINCT rd.device_id {_RUN_DEVICE_FROM} WHERE rd.run_id = ? AND rd.device_id IS NOT NULL AND {_NON_SERVER_ASSET_SQL} AND (rd.status = 'failed' OR rd.status IS NULL OR rd.status NOT IN ('success', 'skipped')){scope_clause}",
            tuple([run_id, *scope_params]),
        ).fetchall()
        retry_ids = [str(r['device_id']) for r in rows if r['device_id']]
        if not retry_ids:
            raise HTTPException(status_code=400, detail='No failed or unknown devices to retry in this batch')
        devices = _load_manual_backup_devices(conn, user, retry_ids)
    return await _run_manual_backup(
        devices=devices,
        user=user,
        trigger='retry',
        collect_startup=False,
    )
