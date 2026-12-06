import uuid
import json
import asyncio
import logging
import time
import re
from typing import Any
from datetime import datetime, timezone
from database import get_db_connection
from services.automation_service import AutomationService
from core.crypto import decrypt_credential
from services.vault_service import resolve_device_credentials
from services.playbook_output_service import cleanup_expired_playbook_outputs, protect_output
from services.network_access_limiter import limited_connect_handler
from services.collection_plan_service import (
    explicit_collector_override,
    filter_devices,
    normalize_device_role,
    should_collect,
)
from services.snmp_collection_policy_service import is_snmp_collection_enabled
from core.interface_utils import normalize_interface_name
# Import inspection service to handle specialized inspection jobs
from services.inspection_service import run_inspection
from core.rbac import authorize_resource
from core.tenant_policy import TENANT_ISOLATION_ENABLED
from services.scheduled_job_authorization import execution_snapshot, manifest_hash
from services.scheduled_job_run_service import (
    claim_scheduled_job_run,
    finalize_scheduled_job_run,
)

logger = logging.getLogger(__name__)

_SAFE_TOPOLOGY_ERROR_CODES = frozenset({
    'collection_policy_disabled',
    'device_not_found',
    'device_offline',
    'credentials_incomplete',
    'platform_unsupported',
    'ssh_authentication_failed',
    'ssh_unreachable',
    'neighbor_parse_failed',
    'topology_discovery_failed',
    'discovery_cancelled',
    'discovery_skipped',
    'redis_publish_unconfirmed',
})


def _safe_topology_error_code(value: object, fallback: str = 'topology_discovery_failed') -> str:
    code = str(value or '').strip().lower()
    return code if code in _SAFE_TOPOLOGY_ERROR_CODES else fallback


def _normalize_topology_device_result(device_id: str, result: object) -> dict:
    """Reduce a collector result to a secret-free per-device completion record."""
    from services.topology_service import topology_error_code

    if isinstance(result, BaseException):
        code = (
            topology_error_code(result)
            if isinstance(result, Exception)
            else 'discovery_cancelled'
        )
        return {'device_id': device_id, 'status': 'failed', 'error_code': _safe_topology_error_code(code)}

    if result is None:
        return {
            'device_id': device_id,
            'status': 'skipped',
            'error_code': 'discovery_skipped',
        }
    if not isinstance(result, dict):
        return {
            'device_id': device_id,
            'status': 'failed',
            'error_code': 'topology_discovery_failed',
        }

    reported_status = str(result.get('status') or '').strip().lower()
    if reported_status in {'failed', 'skipped'}:
        item = {'device_id': device_id, 'status': reported_status}
        error_code = _safe_topology_error_code(result.get('error_code'), fallback='')
        if error_code:
            item['error_code'] = error_code
        return item

    collection_status = str(
        result.get('collection_status')
        or (reported_status if reported_status in {'success', 'no_neighbors'} else '')
    ).strip().lower()
    if collection_status not in {'success', 'no_neighbors'}:
        return {
            'device_id': device_id,
            'status': 'failed',
            'error_code': _safe_topology_error_code(result.get('error_code')),
        }

    redis_confirmed = result.get('redis_publish_confirmed') is True
    item = {
        'device_id': device_id,
        'status': collection_status if redis_confirmed else 'partial',
        'collection_status': collection_status,
        'redis_publish_confirmed': redis_confirmed,
    }
    if not redis_confirmed:
        item['error_code'] = 'redis_publish_unconfirmed'
    return item


def _aggregate_topology_device_results(
    device_results: list[dict],
    *,
    link_rebuild_error_code: str | None = None,
) -> dict:
    complete_statuses = {'success', 'no_neighbors'}
    complete = sum(item.get('status') in complete_statuses for item in device_results)
    failed = sum(item.get('status') == 'failed' for item in device_results)
    skipped = sum(item.get('status') == 'skipped' for item in device_results)
    partial = sum(item.get('status') == 'partial' for item in device_results)
    redis_unconfirmed = sum(item.get('error_code') == 'redis_publish_unconfirmed' for item in device_results)
    is_complete = complete == len(device_results) and not link_rebuild_error_code
    summary = {
        'status': 'complete' if is_complete else 'partial',
        'devices_total': len(device_results),
        'devices_complete': complete,
        'devices_failed': failed,
        'devices_skipped': skipped,
        'devices_partial': partial,
        'redis_publish_unconfirmed': redis_unconfirmed,
        'device_results': device_results,
    }
    if link_rebuild_error_code:
        summary['link_rebuild_error_code'] = _safe_topology_error_code(link_rebuild_error_code)
    return summary


def _pending_topology_summary(topology_devices: list[dict], skipped_devices: list[dict]) -> dict:
    results = [
        {
            'device_id': str(device.get('id') or ''),
            'status': 'skipped',
            'error_code': 'collection_policy_disabled',
        }
        for device in skipped_devices
    ]
    results.extend(
        {'device_id': str(device.get('id') or ''), 'status': 'pending'}
        for device in topology_devices
    )
    return {
        'status': 'pending',
        'devices_total': len(results),
        'devices_complete': 0,
        'devices_failed': 0,
        'devices_skipped': len(skipped_devices),
        'devices_partial': 0,
        'devices_pending': len(topology_devices),
        'redis_publish_unconfirmed': 0,
        'device_results': results,
    }


async def _run_topology_discovery_batch(
    topology_devices: list[dict],
    skipped_devices: list[dict],
    discover_device,
    rebuild_links,
) -> dict:
    tasks = [discover_device(str(device['id'])) for device in topology_devices]
    gathered = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
    by_device_id = {
        str(device.get('id') or ''): _normalize_topology_device_result(str(device.get('id') or ''), result)
        for device, result in zip(topology_devices, gathered)
    }
    device_results = []
    for device in skipped_devices:
        device_results.append({
            'device_id': str(device.get('id') or ''),
            'status': 'skipped',
            'error_code': 'collection_policy_disabled',
        })
    device_results.extend(by_device_id.values())

    rebuild_error_code = None
    try:
        await asyncio.to_thread(rebuild_links)
    except Exception as exc:
        from services.topology_service import topology_error_code

        rebuild_error_code = _safe_topology_error_code(topology_error_code(exc))
        logger.error('Topology link rebuild failed (%s)', rebuild_error_code)
    summary = _aggregate_topology_device_results(device_results, link_rebuild_error_code=rebuild_error_code)
    logger.info('[Scheduler Job] Topology discovery summary: %s', summary)
    return summary

def _select_nsot_scope_device_ids(
    job: dict,
    online_devices: list[dict],
    tagged_device_ids: set[str] | None = None,
) -> list[str]:
    """Apply a saved NSOT job scope to a snapshot of online devices."""
    online_ids = {str(device.get('id') or '') for device in online_devices if device.get('id')}
    scope = str(job.get('device_scope') or 'all').strip().lower()
    raw_filter = job.get('device_filter') or ''

    if scope == 'all':
        selected_ids = online_ids
    elif scope in {'site', 'role'}:
        selected_ids = {
            str(device.get('id') or '')
            for device in online_devices
            if str(device.get(scope) or '') == str(raw_filter).strip()
        }
    elif scope == 'composite':
        try:
            filters = json.loads(raw_filter) if isinstance(raw_filter, str) else raw_filter
        except (TypeError, ValueError):
            logger.warning("Invalid composite filter for NSOT job; refusing to widen its target scope")
            return []
        if not isinstance(filters, dict):
            logger.warning("Composite filter for NSOT job must be an object; refusing to widen its target scope")
            return []
        supported_dimensions = {'site', 'role', 'category', 'platform'}
        if any(key not in supported_dimensions for key in filters):
            logger.warning("Unsupported composite filter dimension for NSOT job; refusing to widen its target scope")
            return []
        filters = {
            key: str(value).strip()
            for key, value in filters.items()
            if value is not None and str(value).strip()
        }
        if not filters:
            logger.warning("Empty composite filter for NSOT job; refusing to target all devices")
            return []
        selected_ids = set()
        for device in online_devices:
            # Keep this contract in sync with JobModal's category filter,
            # which falls back to a role-based Server/Network bucket.
            device_category = device.get('category') or device.get('device_category') or (
                'Server'
                if 'server' in str(device.get('role') or '').lower()
                else 'Network'
            )
            dimensions = {
                'site': device.get('site') or device.get('site_id') or '',
                'role': device.get('role') or '',
                'category': device_category,
                'platform': device.get('platform') or '',
            }
            if all(not filters.get(key) or str(dimensions[key]) == str(filters[key]) for key in dimensions):
                if device.get('id'):
                    selected_ids.add(str(device['id']))
    elif scope in {'tag', 'tags'}:
        selected_ids = tagged_device_ids or set()
    elif scope == 'ip':
        target_ips = {item.strip() for item in re.split(r'[,\n;]+', str(raw_filter)) if item.strip()}
        selected_ids = {
            str(device.get('id') or '')
            for device in online_devices
            if str(device.get('ip_address') or '') in target_ips and device.get('id')
        }
    elif scope in {'ids', 'device_ids'}:
        selected_ids = {item.strip() for item in re.split(r'[,\n;]+', str(raw_filter)) if item.strip()}
    else:
        logger.warning("Unknown NSOT Automation device scope '%s'; no devices will be collected", scope)
        return []

    return sorted(selected_ids & online_ids)


def _resolve_nsot_target_device_ids(job: dict, conn) -> list[str]:
    """Resolve the saved Automation scope to currently online NSOT targets."""
    tenant_id = str(job.get('tenant_id') or '').strip()
    if job.get('authorization_mode') == 'system':
        rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
    else:
        if TENANT_ISOLATION_ENABLED and not tenant_id:
            raise ValueError('Scheduled NSOT job has no tenant boundary')
        if TENANT_ISOLATION_ENABLED:
            rows = conn.execute(
                "SELECT * FROM devices WHERE status = 'online' AND tenant_id = ?",
                (tenant_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
    online_devices = [dict(row) for row in rows]
    scope = str(job.get('device_scope') or 'all').strip().lower()
    tagged_device_ids = None
    if scope in {'tag', 'tags'}:
        raw_filter = job.get('device_filter') or ''
        try:
            config = json.loads(raw_filter) if isinstance(raw_filter, str) else raw_filter
        except (TypeError, ValueError):
            config = {}
        config = config if isinstance(config, dict) else {}
        from services.tag_service import (
            resolve_device_ids_by_condition_groups,
            resolve_device_ids_by_expression,
            resolve_device_ids_by_filter,
        )

        if isinstance(config.get('expression'), dict):
            tagged_device_ids = set(resolve_device_ids_by_expression(conn, config['expression']))
        elif isinstance(config.get('groups'), list):
            tagged_device_ids = set(resolve_device_ids_by_condition_groups(
                conn,
                config['groups'],
                config.get('exclude_tag_ids', []),
            ))
        else:
            groups = config.get('include_groups')
            if groups is None:
                tag_ids = config.get('tag_ids') or []
                groups = [[tag_id] for tag_id in tag_ids] if config.get('match_mode') != 'or' else ([tag_ids] if tag_ids else [])
            tagged_device_ids = set(resolve_device_ids_by_filter(
                conn,
                groups or [],
                config.get('exclude_tag_ids', []),
            ))
    return _select_nsot_scope_device_ids(job, online_devices, tagged_device_ids)


def _is_builtin_arp_sweep_job(job: dict) -> bool:
    return bool(
        job.get('authorization_mode') == 'system'
        and str(job.get('id') or '') == 'arp-daily-sweep'
        and str(job.get('name') or '') == 'ARP 表每日分批采集'
        and str(job.get('job_type') or '') == 'cron'
        and str(job.get('action_type') or '') == 'arp_sweep'
        and str(job.get('cron_expr') or '') == '0 2 * * *'
        and str(job.get('device_scope') or '') == 'all'
        and not str(job.get('device_filter') or '').strip()
        and not str(job.get('commands') or '').strip()
        and not str(job.get('script_id') or '').strip()
        and not bool(job.get('is_config'))
        and not bool(job.get('use_admin_creds'))
        and str(job.get('created_by') or '') == 'system'
    )


def _authorize_scheduled_job_run(conn, job: dict) -> dict | None:
    """Revalidate owner, tenant, permissions and immutable content at run time."""
    if job.get('authorization_mode') == 'system':
        if _is_builtin_arp_sweep_job(job):
            return None
        raise PermissionError('System job identity does not match the built-in ARP sweep')
    if job.get('authorization_mode') != 'snapshot':
        raise PermissionError('Scheduled job requires re-authorization before execution')
    if not str(job.get('created_by_id') or '').strip() or (TENANT_ISOLATION_ENABLED and not str(job.get('tenant_id') or '').strip()):
        raise PermissionError('Scheduled job owner or tenant is missing')
    owner_row = conn.execute(
        """SELECT id, username, role, role_profile, status, tenant_id, scope_mode
             FROM users WHERE id = ?""",
        (job.get('created_by_id'),),
    ).fetchone()
    if not owner_row:
        raise PermissionError('Scheduled job owner no longer exists')
    owner = dict(owner_row)
    if owner.get('status') != 'active':
        raise PermissionError('Scheduled job owner is inactive')
    if TENANT_ISOLATION_ENABLED and str(owner.get('tenant_id') or '') != str(job.get('tenant_id') or ''):
        raise PermissionError('Scheduled job owner no longer belongs to its tenant')
    if not authorize_resource(
        owner, 'scheduled_job', 'execute', tenant_id=str(job.get('tenant_id') or '') or None,
    ):
        raise PermissionError('Scheduled job owner no longer has execution authorization')
    try:
        current_hash = manifest_hash(execution_snapshot(conn, job))
    except Exception as exc:
        raise PermissionError(f'Scheduled job content is no longer valid: {exc}') from exc
    if not current_hash or current_hash != str(job.get('authorization_manifest_hash') or ''):
        raise PermissionError('Scheduled job content changed after approval')
    action_type = str(job.get('action_type') or '')
    allowed_actions = {
        'backup', 'inspection', 'server_check', 'health_check', 'nsot',
        'command', 'script_run',
    }
    if action_type not in allowed_actions:
        raise PermissionError('Scheduled action has no approved execution policy')
    commands = str(job.get('commands') or '').strip()
    script_id = str(job.get('script_id') or '').strip()
    if action_type == 'command' and bool(commands) == bool(script_id):
        raise PermissionError('Command job must contain exactly one approved command source')
    if action_type == 'script_run' and (not script_id or commands):
        raise PermissionError('Script job must use exactly one approved published script')
    if str(job.get('script_id') or '').strip() and action_type not in {'command', 'script_run'}:
        raise PermissionError('Published scripts can only be used by command or script jobs')
    if bool(job.get('is_config')) and action_type not in {'command', 'script_run'}:
        raise PermissionError('Configuration-change mode requires a command or script job')
    if bool(job.get('is_config')) and not str(job.get('config_reason') or '').strip():
        raise PermissionError('Configuration-change job has no approved change reason')
    if bool(job.get('use_admin_creds')) and not authorize_resource(
        owner, 'credential', 'use', tenant_id=str(job.get('tenant_id') or '') or None,
    ):
        raise PermissionError('Scheduled job owner no longer has privileged credential authorization')
    return owner


def _authorize_scheduled_job_targets(conn, owner: dict, job: dict, device_ids: list[str]) -> dict[str, dict]:
    if not device_ids:
        return {}
    unique_ids = list(dict.fromkeys(str(value) for value in device_ids if str(value)))
    placeholders = ','.join('?' for _ in unique_ids)
    rows = conn.execute(
        f"SELECT * FROM devices WHERE id IN ({placeholders})",
        unique_ids,
    ).fetchall()
    device_map = {str(row['id']): dict(row) for row in rows}
    if len(device_map) != len(unique_ids):
        raise PermissionError('One or more scheduled job targets no longer exist')
    for device_id in unique_ids:
        device = device_map[device_id]
        tenant_id = str(device.get('tenant_id') or '')
        if TENANT_ISOLATION_ENABLED and tenant_id != str(job.get('tenant_id') or ''):
            raise PermissionError('Scheduled job target is outside its approved tenant')
        scope = {
            'tenant_id': tenant_id,
            'site_id': device.get('site_id') or device.get('site'),
            'device_group_id': device.get('device_group_id'),
        }
        if not authorize_resource(owner, 'scheduled_job', 'execute', **scope):
            raise PermissionError(f"Owner no longer has scheduled execution access to device {device_id}")
        if job.get('use_admin_creds') and not authorize_resource(owner, 'credential', 'use', **scope):
            raise PermissionError(f"Owner no longer has privileged credential use access to device {device_id}")
    return device_map


def _scheduled_job_max_targets(conn, job: dict) -> int | None:
    if job.get("authorization_mode") == "system":
        return None
    grant_id = str(job.get("current_authorization_grant_id") or "").strip()
    if not grant_id:
        return 0
    row = conn.execute(
        "SELECT max_targets FROM scheduled_job_authorization_grants WHERE grant_id = ? AND job_id = ?",
        (grant_id, str(job.get("id") or "")),
    ).fetchone()
    return int(row["max_targets"] or 0) if row else 0


def _scheduled_occurrence_time(job_id: str, scheduled_for: datetime | str | None = None) -> datetime:
    if scheduled_for is not None:
        value = scheduled_for if isinstance(scheduled_for, datetime) else datetime.fromisoformat(str(scheduled_for).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.astimezone()
        return value.astimezone(timezone.utc)

    from core.scheduler_manager import scheduler

    scheduled = scheduler.get_job(f"dyn_{job_id}")
    if scheduled is not None:
        if hasattr(scheduled.trigger, "run_date") and scheduled.trigger.run_date is not None:
            value = scheduled.trigger.run_date
            if value.tzinfo is None:
                value = value.replace(tzinfo=scheduler.timezone)
            return value.astimezone(timezone.utc)
        trigger = scheduled.trigger
        get_prev = getattr(trigger, "get_prev_fire_time", None)
        if callable(get_prev):
            now = datetime.now(trigger.timezone)
            previous = get_prev(None, now)
            if previous is not None:
                return previous.astimezone(timezone.utc)

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT job_type, scheduled_at, cron_expr FROM scheduled_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row and str(row["job_type"] or "") == "once" and row["scheduled_at"]:
            value = datetime.fromisoformat(str(row["scheduled_at"]).replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.astimezone()
            return value.astimezone(timezone.utc)
        if row and str(row["job_type"] or "") == "cron" and row["cron_expr"]:
            try:
                from datetime import timedelta
                from croniter import croniter
                tz = getattr(scheduler, "timezone", None) or datetime.now().astimezone().tzinfo
                now_local = datetime.now(tz)
                previous = croniter(str(row["cron_expr"]).strip(), now_local + timedelta(seconds=1)).get_prev(datetime)
                if previous.tzinfo is None:
                    previous = previous.replace(tzinfo=tz)
                return previous.astimezone(timezone.utc)
            except Exception as exc:
                logger.warning("Failed to compute previous cron occurrence for %s (%s): %s", job_id, row["cron_expr"], exc)
    finally:
        conn.close()
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def _normalized_scheduled_run_status(value: Any) -> str:
    status = str(value or "").strip().lower()
    return {
        "success": "succeeded",
        "succeeded": "succeeded",
        "partial": "partial_failure",
        "partial_failure": "partial_failure",
        "failed": "failed",
        "denied": "denied",
        "skipped": "skipped",
        "unknown": "unknown",
    }.get(status, "unknown")


def _record_scheduled_job_claim_denial_in_history(claim: dict[str, Any]) -> None:
    """Keep pre-ledger execution history readable for M5 claim-time refusals."""
    job = dict(claim.get("job") or {})
    run = dict(claim.get("run") or {})
    execution_id = str(claim.get("run_id") or run.get("run_id") or "").strip()
    job_id = str(job.get("id") or run.get("job_id") or "").strip()
    if not execution_id or not job_id:
        return

    conn = get_db_connection()
    try:
        created_by = str(job.get("created_by") or "system").strip() or "system"
        created_by_id = str(job.get("created_by_id") or "").strip()
        owner_row = None
        if created_by_id:
            owner_row = conn.execute(
                "SELECT tenant_id, username FROM users WHERE id = ?",
                (created_by_id,),
            ).fetchone()
        if not owner_row and created_by:
            owner_row = conn.execute(
                "SELECT tenant_id, username FROM users WHERE username = ?",
                (created_by,),
            ).fetchone()
        if owner_row:
            created_by = str(owner_row["username"] or created_by)
        tenant_id = str(owner_row["tenant_id"] if owner_row else job.get("tenant_id") or "").strip()
        reason = str(claim.get("error") or run.get("error_summary") or "作业授权校验未通过")
        phases_json = json.dumps(
            {"authorization": {"status": "denied", "reason": reason}},
            ensure_ascii=False,
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """INSERT INTO playbook_executions
                   (id, scenario_id, scenario_name, platform, device_ids, variables,
                    status, dry_run, author, concurrency, phases_json, results_json,
                    created_at, updated_at, tenant_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (id) DO NOTHING""",
            (
                execution_id, f"scheduled:{job_id}", str(job.get("name") or run.get("job_name") or job_id),
                "mixed", "[]", "{}", "denied", 0, created_by, 1,
                phases_json, "{}", now, now, tenant_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


async def run_scheduled_automation_job(job_id: str, scheduled_for: datetime | str | None = None) -> dict:
    """Claim the scheduled occurrence, enforce its grant, execute and finalize its audit row."""
    occurrence = _scheduled_occurrence_time(job_id, scheduled_for)
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return {"claimed": False, "status": "skipped", "reason": "job_not_found"}
        job = dict(row)
        try:
            approved_hash = manifest_hash(execution_snapshot(conn, job))
        except Exception as exc:
            approved_hash = ""
            logger.warning("Could not compute scheduled job approval snapshot for %s: %s", job_id, exc)
        claim = claim_scheduled_job_run(
            conn, job_id=job_id, scheduled_for=occurrence,
            authorized_manifest_hash=approved_hash,
        )
    finally:
        conn.close()

    if not claim.get("claimed"):
        if claim.get("status") == "denied":
            try:
                _record_scheduled_job_claim_denial_in_history(claim)
            except Exception:
                # The immutable scheduled-job ledger remains authoritative. Keep
                # the scheduler alive if the compatibility projection is unavailable.
                logger.exception("Could not project denied scheduled job run into execution history")
        return claim

    run_id = str(claim["run_id"])
    job_snapshot = dict(claim.get("job") or {})
    run_count_before = int(job_snapshot.get("run_count") or 0)
    try:
        result = await _run_scheduled_automation_job_body(job_id, run_id=run_id)
        result = result if isinstance(result, dict) else {}
        status = _normalized_scheduled_run_status(result.get("status"))
        target_count = int(result.get("target_count") or 0)
        success_count = int(result.get("success_count") or 0)
        failed_count = int(result.get("failed_count") or 0)
        summary = str(result.get("summary") or "")
        execution_id = str(result.get("execution_id") or run_id)
    except Exception as exc:
        logger.exception("Scheduled job %s run %s raised unexpectedly", job_id, run_id)
        status, target_count, success_count, failed_count = "unknown", 0, 0, 0
        summary, execution_id = str(exc), run_id

    final_conn = get_db_connection()
    try:
        return finalize_scheduled_job_run(
            final_conn,
            job=job_snapshot,
            run_id=run_id,
            status=status,
            target_count=target_count,
            success_count=success_count,
            failed_count=failed_count,
            summary=summary,
            execution_id=execution_id,
            run_count_before=run_count_before,
        )
    finally:
        final_conn.close()


async def _run_scheduled_automation_job_body(job_id: str, *, run_id: str) -> dict:
    """
    核心执行逻辑：
    1. 获取作业定义
    2. 解析目标设备
    3. 获取脚本内容
    4. 批量执行
    5. 记录执行历史 (SURFACE IN EXECUTION HISTORY TAB)
    6. 更新状态 & 发送告警
    """
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row or not row['enabled']:
            return {"status": "skipped", "target_count": 0, "summary": "作业不存在或已停用"}
        job = dict(row)
        try:
            owner = _authorize_scheduled_job_run(conn, job)
        except PermissionError as exc:
            now = datetime.now().isoformat()
            created_by = str(job.get('created_by') or 'system').strip() or 'system'
            created_by_id = str(job.get('created_by_id') or '').strip()
            owner_row = None
            if created_by_id:
                owner_row = conn.execute(
                    "SELECT tenant_id FROM users WHERE id = ?",
                    (created_by_id,),
                ).fetchone()
            if not owner_row and created_by:
                owner_row = conn.execute(
                    "SELECT tenant_id FROM users WHERE username = ?",
                    (created_by,),
                ).fetchone()
            tenant_value = owner_row['tenant_id'] if owner_row is not None else job.get('tenant_id')
            tenant_id = str(tenant_value or '').strip()
            execution_id = run_id
            phases_json = json.dumps({
                'authorization': {
                    'status': 'denied',
                    'reason': str(exc),
                },
            }, ensure_ascii=False)
            conn.execute(
                '''INSERT INTO playbook_executions
                   (id, scenario_id, scenario_name, platform, device_ids, variables,
                    status, dry_run, author, concurrency, phases_json, results_json,
                    created_at, updated_at, tenant_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    execution_id, f"scheduled:{job_id}", str(job.get('name') or job_id),
                    'mixed', '[]', '{}', 'denied', 0, created_by, 1,
                    phases_json, '{}', now, now, tenant_id,
                ),
            )
            conn.execute(
                "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                (now, 'denied', job_id),
            )
            conn.commit()
            logger.warning("[Scheduler] Refused unauthorized job %s: %s", job_id, exc)
            return {"status": "denied", "execution_id": execution_id, "summary": str(exc)}

        action_type = str(job.get('action_type') or '').strip().lower()
        if action_type == 'arp_sweep':
            if not _is_builtin_arp_sweep_job(job):
                raise PermissionError('ARP sweep is reserved for the built-in bounded system job')
            logger.info("[Scheduler] Starting bounded system ARP sweep (%s)", job_id)
            try:
                from services.ip_locator_service import run_arp_sweep

                result = await asyncio.to_thread(run_arp_sweep)
                run_status = 'skipped' if result.get('skipped') else 'success'
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, run_status, job_id),
                )
                conn.commit()
                successful_devices = sum(
                    1 for item in result.get('device_results') or [] if item.get('success')
                )
                return {
                    'status': run_status,
                    'target_count': int(result.get('eligible_devices') or 0),
                    'success_count': successful_devices,
                    'failed_count': max(0, len(result.get('device_results') or []) - successful_devices),
                    'execution_id': run_id,
                    'summary': (
                        f"ARP 分批采集：本批 {len(result.get('device_results') or [])} 台，"
                        f"新增/更新观测 {int(result.get('collected_entries') or 0)} 条"
                    ),
                }
            except Exception as exc:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, 'failed', job_id),
                )
                conn.commit()
                logger.exception("[Scheduler] ARP sweep failed (%s)", job_id)
                return {'status': 'failed', 'execution_id': run_id, 'summary': f'ARP sweep failed: {exc}'}

        if action_type == 'nsot':
            # The full NSOT system refresh is retired. The migration soft-deletes
            # its built-in job; fail closed if an old user job is still enabled.
            now = datetime.now().isoformat()
            conn.execute(
                "UPDATE scheduled_jobs SET enabled = 0, status = 'disabled', last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                (now, 'retired', job_id),
            )
            conn.commit()
            logger.warning("[Scheduler] Retired legacy NSOT scheduled job %s without collecting devices", job_id)
            return {
                'status': 'skipped', 'target_count': 0, 'execution_id': run_id,
                'summary': '全量 NSOT 定时采集已下线；请在资产 NSOT 页面手动更新',
            }

        if action_type in {'bgp_neighbors', 'ospf_neighbors'}:
            protocol = 'bgp' if action_type == 'bgp_neighbors' else 'ospf'
            try:
                device_ids = _resolve_nsot_target_device_ids(job, conn)
                if owner is not None:
                    _authorize_scheduled_job_targets(conn, owner, job, device_ids)
            except Exception as exc:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, 'denied', job_id),
                )
                conn.commit()
                logger.warning("[Scheduler] Refused %s neighbor job %s due to invalid scope: %s", protocol.upper(), job_id, exc)
                return {"status": "denied", "target_count": 0, "summary": str(exc)}
            if not device_ids:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, 'skipped', job_id),
                )
                conn.commit()
                logger.warning("[Scheduler] %s neighbor job %s skipped: no online target matches its saved scope", protocol.upper(), job_id)
                return {"status": "skipped", "target_count": 0, "summary": "没有在线设备匹配已批准范围"}
            max_targets = _scheduled_job_max_targets(conn, job)
            if max_targets is not None and max_targets > 0 and len(device_ids) > max_targets:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, "denied", job_id),
                )
                conn.commit()
                return {
                    "status": "denied", "target_count": len(device_ids),
                    "summary": f"当前范围匹配 {len(device_ids)} 台设备，超过授权上限 {max_targets} 台",
                }

            logger.info(
                "[Scheduler] Starting %s neighbor collection: %s (%s), target_devices=%s",
                protocol.upper(), job['name'], job_id, len(device_ids),
            )
            try:
                result = await asyncio.to_thread(
                    sync_routing_neighbors_job,
                    device_ids=set(device_ids),
                    explicit_protocols={protocol},
                )
                successful_collectors = set(result.get('collected_protocols') or [])
                if protocol not in successful_collectors:
                    run_status = 'failed'
                elif int(result.get('failed_devices') or 0) > 0:
                    run_status = 'partial'
                else:
                    run_status = 'success'
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, run_status, job_id),
                )
                conn.commit()
                logger.info(
                    "[Scheduler] %s neighbor collection completed: %s (%s), status=%s, target_devices=%s",
                    protocol.upper(),
                    job['name'],
                    job_id,
                    run_status,
                    len(device_ids),
                )
                return {
                    "status": run_status,
                    "target_count": int(result.get("target_count") or len(device_ids)),
                    "success_count": int(result.get("updated_devices") or 0),
                    "failed_count": int(result.get("failed_devices") or 0),
                    "execution_id": run_id,
                    "summary": f"{protocol.upper()} 邻居采集" + {
                        "success": "成功", "partial": "部分成功", "failed": "失败或无有效快照",
                    }[run_status],
                }
            except Exception as exc:
                now = datetime.now().isoformat()
                conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                    (now, 'failed', job_id),
                )
                logger.exception("[Scheduler] %s neighbor collection failed: %s (%s)", protocol.upper(), job['name'], job_id)
                conn.commit()
                return {
                    "status": "failed", "target_count": len(device_ids),
                    "failed_count": len(device_ids), "execution_id": run_id,
                    "summary": f"{protocol.upper()} 邻居采集失败: {exc}",
                }

        # 1. 确定设备范围
        device_ids = []
        tenant_id = str(job.get('tenant_id') or '').strip()
        if TENANT_ISOLATION_ENABLED and not tenant_id:
            raise PermissionError('Scheduled job has no tenant boundary')
        if job['device_scope'] == 'all':
            if TENANT_ISOLATION_ENABLED:
                rows = conn.execute("SELECT id FROM devices WHERE tenant_id = ?", (tenant_id,)).fetchall()
            else:
                rows = conn.execute("SELECT id FROM devices").fetchall()
            device_ids = [r['id'] for r in rows]
        elif job['device_scope'] == 'composite':
            try:
                comp = json.loads(job['device_filter'] or '{}')
            except (TypeError, ValueError):
                raise ValueError('Invalid composite device filter; refusing to widen scope')
            supported = {'site', 'role', 'category', 'platform'}
            if (
                not isinstance(comp, dict)
                or not comp
                or set(comp) - supported
                or not any(str(value or '').strip() for value in comp.values())
            ):
                raise ValueError('Empty or unsupported composite device filter; refusing to widen scope')
            conditions = ["tenant_id = ?"] if TENANT_ISOLATION_ENABLED else []
            params = [tenant_id] if TENANT_ISOLATION_ENABLED else []
            if comp.get('site'):
                conditions.append("site = ?")
                params.append(comp['site'])
            if comp.get('role'):
                conditions.append("role = ?")
                params.append(comp['role'])
            if comp.get('category'):
                conditions.append("category = ?")
                params.append(comp['category'])
            if comp.get('platform'):
                conditions.append("platform = ?")
                params.append(comp['platform'])
            where_clause = " WHERE " + " AND ".join(conditions)
            rows = conn.execute(f"SELECT id FROM devices{where_clause}", params).fetchall()
            device_ids = [r['id'] for r in rows]
        elif job['device_scope'] == 'site':
            tenant_clause = " AND tenant_id = ?" if TENANT_ISOLATION_ENABLED else ""
            params = (job['device_filter'], tenant_id) if TENANT_ISOLATION_ENABLED else (job['device_filter'],)
            rows = conn.execute(f"SELECT id FROM devices WHERE site = ?{tenant_clause}", params).fetchall()
            device_ids = [r['id'] for r in rows]
        elif job['device_scope'] == 'role':
            tenant_clause = " AND tenant_id = ?" if TENANT_ISOLATION_ENABLED else ""
            params = (job['device_filter'], tenant_id) if TENANT_ISOLATION_ENABLED else (job['device_filter'],)
            rows = conn.execute(f"SELECT id FROM devices WHERE role = ?{tenant_clause}", params).fetchall()
            device_ids = [r['id'] for r in rows]
        elif job['device_scope'] in ('tag', 'tags'):
            # Resolve the saved AND/OR/NOT expression with the same tag
            # service used by interactive target resolution.
            try:
                config = json.loads(job['device_filter'] or '{}')
            except (TypeError, ValueError):
                raise ValueError('Invalid tag device filter; refusing to widen scope')
            if not isinstance(config, dict):
                raise ValueError('Invalid tag device filter; refusing to widen scope')
            from services.tag_service import (
                resolve_device_ids_by_condition_groups,
                resolve_device_ids_by_expression,
                resolve_device_ids_by_filter,
            )
            condition_groups = None
            if isinstance(config.get('expression'), dict):
                device_ids = resolve_device_ids_by_expression(conn, config['expression'])
            else:
                condition_groups = config.get('groups')
            if not isinstance(config.get('expression'), dict) and isinstance(condition_groups, list):
                device_ids = resolve_device_ids_by_condition_groups(
                    conn,
                    condition_groups,
                    config.get('exclude_tag_ids', []),
                )
            elif not isinstance(config.get('expression'), dict):
                groups = config.get('include_groups')
                if groups is None:
                    tag_ids = config.get('tag_ids') or []
                    groups = (
                        [[tag_id] for tag_id in tag_ids]
                        if config.get('match_mode') != 'or'
                        else ([tag_ids] if tag_ids else [])
                    )
                device_ids = resolve_device_ids_by_filter(
                    conn,
                    groups or [],
                    config.get('exclude_tag_ids', []),
                )
        elif job['device_scope'] == 'ip':
            # Support targeting by IP address directly
            target_ips = [i.strip() for i in (job['device_filter'] or '').split(',') if i.strip()]
            if target_ips:
                placeholders = ','.join(['?'] * len(target_ips))
                tenant_clause = " AND tenant_id = ?" if TENANT_ISOLATION_ENABLED else ""
                params = [*target_ips, tenant_id] if TENANT_ISOLATION_ENABLED else target_ips
                rows = conn.execute(f"SELECT id FROM devices WHERE ip_address IN ({placeholders}){tenant_clause}", params).fetchall()
                device_ids = [r['id'] for r in rows]
        else: # ids
            device_ids = [i.strip() for i in (job['device_filter'] or '').split(',') if i.strip()]

        device_map = _authorize_scheduled_job_targets(conn, owner or {}, job, device_ids)
        device_ids = list(device_map.keys())
        max_targets = _scheduled_job_max_targets(conn, job)
        if max_targets is not None and max_targets > 0 and len(device_ids) > max_targets:
            now = datetime.now().isoformat()
            conn.execute(
                "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                (now, "denied", job_id),
            )
            conn.commit()
            return {
                "status": "denied", "target_count": len(device_ids),
                "summary": f"当前范围匹配 {len(device_ids)} 台设备，超过授权上限 {max_targets} 台",
            }

        if not device_ids:
            logger.warning(f"Job {job_id} has no target devices.")
            now = datetime.now().isoformat()
            conn.execute(
                "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                (now, 'skipped', job_id),
            )
            conn.commit()
            return {"status": "skipped", "target_count": 0, "summary": "没有设备匹配已批准范围"}

        # ── SPECIAL HANDLING FOR INSPECTION JOBS ──
        # If the job is marked as an inspection, we divert it to the specialized
        # inspection engine. This ensures we get smart analysis, health scoring,
        # and Excel report support, which the generic command runner lacks.
        if job['action_type'] == 'inspection':
            logger.info(f"Diverting scheduled job {job_id} ({job['name']}) to inspection engine.")
            
            # Parse check items from commands field (comma-separated or newline-separated) or script.
            #
            # IMPORTANT: a shell *collector* script (e.g. the built-in 'insp_linux_full'
            # comprehensive inspection) must NOT be split line-by-line into check_items —
            # doing so produces hundreds of bogus "items" that filter out every real
            # inspection metric, leaving the run with empty metrics. We only derive
            # check_items from a plain comma/newline list in the `commands` field.
            # When a script_id is set we leave check_items=None so the inspection engine
            # runs its full metric set / comprehensive script for the device platform.
            custom_check_items = None
            if not job.get('script_id') and job['commands']:
                custom_check_items = [c.strip() for c in re.split(r'[,\n]', job['commands']) if c.strip()]
            
            # NOTE: schedule_id must be None here.
            # scheduled_jobs.id ≠ inspection_schedules.id — passing the job_id
            # would violate the FK constraint on inspection_runs.schedule_id.
            # We embed the job_id in created_by for traceability instead.
            loop = asyncio.get_event_loop()
            inspection_result = await loop.run_in_executor(
                None,
                lambda: run_inspection(
                    scope_type='devices',
                    scope_filter=','.join(device_ids),
                    trigger_type='scheduled',
                    schedule_id=None,
                    created_by=f'scheduler:{job_id}',
                    check_items=custom_check_items,
                    use_admin_creds=bool(job.get('use_admin_creds', 0))
                )
            )
            
            run_status = 'success' if inspection_result.get('success') else 'failed'
            conn.execute(
                "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
                (datetime.now().isoformat(), run_status, job_id)
            )
            conn.commit()
            return {
                "status": run_status,
                "target_count": int(inspection_result.get("total_devices") or len(device_ids)),
                "success_count": int(inspection_result.get("success_count") or 0),
                "failed_count": int(inspection_result.get("failed_count") or 0),
                "execution_id": str(inspection_result.get("run_id") or ""),
                "summary": str(inspection_result.get("message") or "巡检执行已完成"),
            }


        # 2. 获取命令或脚本内容
        commands_str = job['commands'] or ""
        script_name = "Scheduled Job"
        is_shell_script = False
        if job['script_id']:
            script = conn.execute("SELECT name, content, script_type FROM scripts WHERE id = ?", (job['script_id'],)).fetchone()
            if script:
                commands_str = script['content']
                script_name = script['name']
                # Row mappings use direct indexing; legacy script_type values may be NULL.
                if script['script_type'] == 'shell':
                    is_shell_script = True
        
        if not is_shell_script and commands_str.strip().startswith('#!'):
            is_shell_script = True

        # NOTE: We do NOT pre-wrap shell scripts here.
        # The execution path branches per device based on asset_type:
        #   - Linux/server  → LinuxDriver (Paramiko exec_command, native script support)
        #   - Network device → NetmikoDriver (Netmiko send_command, needs base64 wrapping)
        # Wrapping is done per-device inside the loop below.
        if not is_shell_script:
            commands = [c.strip() for c in commands_str.split('\n') if c.strip()]
        else:
            commands = []  # shell scripts are executed via per-device path below
        
        # 3. 初始化执行历史记录 (Surface in Execution History)
        execution_id = run_id
        now_iso = datetime.now().isoformat()
        
        conn.execute(
            '''INSERT INTO playbook_executions 
               (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (execution_id, f"scheduled:{job_id}", job['name'], 'mixed', 
             json.dumps(device_ids), '{}', 'running', 0,
             # scenario_id identifies scheduled runs; author remains the
             # scheduled job creator for history attribution and retention.
             str(job.get('created_by') or 'system'),
             5, now_iso, now_iso)
        )
        cleanup_expired_playbook_outputs(conn)
        conn.commit()

        # 4. 执行（并行，最多 10 并发）
        total_failed = 0
        total_success = 0
        failure_details = []
        results_lock = asyncio.Lock()

        service = AutomationService(driver_type='netmiko') # 默认 netmiko

        # 预加载所有设备信息，避免在并发任务中重复查询
        device_rows = conn.execute(
            f"SELECT * FROM devices WHERE id IN ({','.join('?' * len(device_ids))})",
            device_ids
        ).fetchall()
        device_map = {row['id']: dict(row) for row in device_rows}

        async def _execute_single_device(dev_id: str):
            nonlocal total_failed, total_success

            device = device_map.get(dev_id)
            if not device:
                async with results_lock:
                    total_failed += 1
                    failure_details.append(f"设备 {dev_id} 不存在")
                return

            d = dict(device)
            if d.get('platform_profile_id') and not (action_type == 'script_run' and job.get('script_id')):
                # Unbound raw commands on a profile-bound network device must
                # use a published registry action. Approved script_run jobs
                # are bound to a released script + SHA-256 snapshot + grant.
                err_msg = f"设备 {d.get('hostname') or dev_id} 已绑定平台，计划任务必须使用 platform action_code"
                now_err = datetime.now().isoformat()
                err_phase = {'execute': {'status': 'failed', 'commands': commands or [], 'output': err_msg}}
                p_enc, p_json, p_exp, _ = protect_output(err_phase)
                err_conn = get_db_connection()
                try:
                    err_conn.execute(
                        '''INSERT INTO execution_device_results
                           (id, execution_id, device_id, hostname, ip_address, status, error_message, phases_json, phases_encrypted, raw_output_expires_at, started_at, completed_at, duration_ms)
                           VALUES (?, ?, ?, ?, ?, 'failed', ?, ?, ?, ?, ?, ?, 0)''',
                        (str(uuid.uuid4()), execution_id, dev_id, d.get('hostname') or '', d.get('ip_address') or '', err_msg, p_json, p_enc, p_exp, now_err, now_err),
                    )
                    err_conn.commit()
                finally:
                    err_conn.close()
                async with results_lock:
                    total_failed += 1
                    failure_details.append(err_msg)
                return
            creds = resolve_device_credentials(d)
            if job.get('use_admin_creds', 0) == 1:
                d['username'] = creds.get('admin_username') or ''
                d['password'] = creds.get('admin_password') or ''
                d['enable_password'] = creds.get('enable_password') or ''
                logger.info(f"[Scheduler] Using admin/privileged credentials (User: '{d.get('username', 'unknown')}') for device {d.get('hostname', d.get('ip_address'))} (use_admin_creds=1)")
            else:
                d['username'] = creds.get('normal_username') or ''
                d['password'] = creds.get('normal_password') or ''
                d['enable_password'] = creds.get('enable_password') or ''
                logger.info(f"[Scheduler] Using normal credentials (User: '{d.get('username', 'unknown')}') for device {d.get('hostname', d.get('ip_address'))}")

            # 记录设备开始执行（使用独立连接，避免并发冲突）
            dev_started_at = datetime.now().isoformat()
            dev_started_monotonic = time.monotonic()
            dev_result_id = str(uuid.uuid4())
            dev_conn = get_db_connection()
            try:
                dev_conn.execute(
                    '''INSERT INTO execution_device_results 
                       (id, execution_id, device_id, hostname, ip_address, status, started_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    (dev_result_id, execution_id, dev_id, d['hostname'], d['ip_address'], 'running', dev_started_at)
                )
                dev_conn.commit()
            finally:
                dev_conn.close()

            try:
                loop = asyncio.get_event_loop()

                # ── Per-device execution path ────────────────────────────────
                platform = str(d.get('platform') or '').lower()
                category = str(d.get('device_category') or '').lower()
                is_server = any(t in platform for t in ('linux', 'ubuntu', 'centos', 'debian', 'redhat', 'server')) or 'server' in category

                if is_shell_script and is_server:
                    # Linux/server: use LinuxDriver via SCRIPT mode.
                    d['asset_type'] = 'server'
                    exec_results_raw = await loop.run_in_executor(
                        None,
                        lambda: service.orchestrator.execute_single(d, 'script', commands_str)
                    )
                    logger.info(f"[Scheduler] Linux execution raw result for {d.get('hostname')}: success={exec_results_raw.get('success')}, err={exec_results_raw.get('stderr') or exec_results_raw.get('error')}")
                    stdout = str(exec_results_raw.get('stdout') or exec_results_raw.get('output') or '')
                    stderr = str(exec_results_raw.get('stderr') or exec_results_raw.get('error') or '')
                    output = stdout.strip()
                    if stderr.strip():
                        output = f"{output}\n[stderr]\n{stderr.strip()}".strip()
                    exec_results = [{
                        'success': exec_results_raw.get('success', False),
                        'output': output,
                        'error': stderr,
                    }]

                elif is_shell_script and not is_server:
                    # Network device: must use base64 wrapping + sentinel markers
                    import base64 as _b64
                    tmp_file = f"/tmp/netops_{uuid.uuid4().hex}.sh"
                    res_file = f"{tmp_file}.log"
                    encoded_script = _b64.b64encode(commands_str.encode()).decode()
                    _sentinel_begin = "---NETOPS_BEGIN---"
                    _sentinel_end   = "---NETOPS_END---"
                    wrapped = (
                        f"echo '{encoded_script}' | base64 -d > {tmp_file}; "
                        f"printf '\\n{_sentinel_begin}\\n'; "
                        f"/bin/bash {tmp_file} > {res_file} 2>&1; "
                        f"sleep 1; cat {res_file}; "
                        f"printf '\\n{_sentinel_end}\\n'; "
                        f"rm -f {tmp_file} {res_file}"
                    )
                    exec_results = await loop.run_in_executor(
                        None,
                        lambda: service.execute_commands(d, [wrapped], is_config=False)
                    )

                else:
                    # Plain CLI commands (both Linux and network devices)
                    cmds_snapshot = list(commands)  # capture for lambda closure
                    # is_config selects network-device configuration mode.
                    # Linux hosts execute shell commands directly; sending them
                    # through a network driver's config path would be invalid.
                    use_network_config_mode = bool(job.get('is_config')) and not is_server
                    exec_results = await loop.run_in_executor(
                        None,
                        lambda: service.execute_commands(d, cmds_snapshot, is_config=use_network_config_mode)
                    )
                    log_summary = [(r.get('success'), r.get('stderr') or r.get('error') or '') for r in exec_results]
                    logger.info(f"[Scheduler] CLI execution raw result for {d.get('hostname')}: {log_summary}")

                # ── Normalise output ─────────────────────────────────────────
                def _get_output(r: dict) -> str:
                    out_val = r.get('output') or r.get('stdout') or ''
                    err_val = r.get('error') or r.get('stderr') or ''
                    if not out_val and err_val:
                        return f"ERROR: {err_val}"
                    if out_val and err_val:
                        return f"{out_val}\n[stderr]\n{err_val}"
                    return out_val

                success = all(r.get('success', False) for r in exec_results)

                processed_commands = []
                business_anomaly = False
                anomaly_msg = ""
                _sentinel_begin = "---NETOPS_BEGIN---"
                _sentinel_end   = "---NETOPS_END---"

                cmd_iter = iter(cmds_snapshot) if not is_shell_script else None
                for r in exec_results:
                    out = str(_get_output(r))
                    if is_shell_script and not is_server:
                        if _sentinel_begin in out and _sentinel_end in out:
                            out = out.split(_sentinel_begin)[-1].split(_sentinel_end)[0].strip()
                        elif _sentinel_begin in out:
                            out = out.split(_sentinel_begin)[-1].strip() + "\n[Warning: Execution might be incomplete]"

                    cmd_label = next(cmd_iter, None) if cmd_iter else None
                    if cmd_label:
                        if job.get('is_config'):
                            cmd_str = " | ".join(cmds_snapshot)
                            processed_commands.append(f"# {cmd_str}\n{out}")
                        else:
                            processed_commands.append(f"# {cmd_label}\n{out}")
                    else:
                        processed_commands.append(out)

                    lines = out.split('\n')
                    found_crit = False
                    for line in lines:
                        if "CRITICAL" in line or "ERROR" in line:
                            business_anomaly = True
                            found_crit = True
                            clean_line = " ".join(line.split())
                            anomaly_msg = f"检测到严重异常: {clean_line}"
                            break

                    if not found_crit:
                        for line in lines:
                            if "WARNING" in line:
                                clean_line = " ".join(line.split())
                                anomaly_msg = f"检测到警告: {clean_line}"
                                break

                if success and not business_anomaly:
                    phase_status = "success"
                    async with results_lock:
                        total_success += 1
                else:
                    phase_status = "failed"
                    async with results_lock:
                        total_failed += 1
                        if success and business_anomaly:
                            failure_details.append(f"设备 {d['hostname'] or d['ip_address']} 业务异常: {anomaly_msg}")
                        elif not success:
                            failure_details.append(f"设备 {d['hostname'] or d['ip_address']} 执行失败")

                combined_output = '\n'.join(processed_commands).strip()
                display_commands = [script_name] if is_shell_script else (commands or [])
                phase_data = {
                    "execute": {
                        "status": phase_status,
                        "commands": display_commands,
                        "output": combined_output
                    }
                }

                dev_completed_at = datetime.now().isoformat()
                duration_ms = max(0, int((time.monotonic() - dev_started_monotonic) * 1000))
                phases_encrypted, phases_json, raw_output_expires_at, _output_encrypted = protect_output(phase_data)
                upd_conn = get_db_connection()
                try:
                    upd_conn.execute(
                        '''UPDATE execution_device_results 
                           SET status = ?, error_message = ?, phases_json = ?, phases_encrypted = ?,
                               raw_output_expires_at = ?, completed_at = ?, duration_ms = ?
                           WHERE id = ?''',
                        (phase_status,
                         anomaly_msg if business_anomaly else ("" if success else "Command failure"),
                         phases_json, phases_encrypted, raw_output_expires_at, dev_completed_at,
                         duration_ms, dev_result_id)
                    )
                    upd_conn.commit()
                finally:
                    upd_conn.close()

            except Exception as e:
                async with results_lock:
                    total_failed += 1
                    failure_details.append(f"设备 {d['hostname'] or d['ip_address']} 异常: {str(e)}")

                dev_completed_at = datetime.now().isoformat()
                duration_ms = max(0, int((time.monotonic() - dev_started_monotonic) * 1000))
                error_phase = {"execute": {"status": "failed", "commands": [], "output": str(e)}}
                phases_encrypted, phases_json, raw_output_expires_at, _output_encrypted = protect_output(error_phase)
                err_conn = get_db_connection()
                try:
                    err_conn.execute(
                        '''UPDATE execution_device_results 
                           SET status = ?, error_message = ?, phases_json = ?, phases_encrypted = ?,
                               raw_output_expires_at = ?, completed_at = ?, duration_ms = ?
                           WHERE id = ?''',
                        ("failed", str(e), phases_json, phases_encrypted, raw_output_expires_at,
                         dev_completed_at, duration_ms, dev_result_id)
                    )
                    err_conn.commit()
                finally:
                    err_conn.close()

        # 并发执行，最多 10 个设备同时运行
        _CONCURRENCY = 10
        semaphore = asyncio.Semaphore(_CONCURRENCY)

        async def _throttled(dev_id: str):
            async with semaphore:
                await _execute_single_device(dev_id)

        await asyncio.gather(*[_throttled(did) for did in device_ids])

        # 5. 更新总执行记录状态
        final_playbook_status = "success" if total_failed == 0 else ("failed" if total_success == 0 else "partial")
        conn.execute(
            '''UPDATE playbook_executions 
               SET status = ?, total_devices = ?, success_count = ?, failed_count = ?, updated_at = ?
               WHERE id = ?''',
            (final_playbook_status, len(device_ids), total_success, total_failed, datetime.now().isoformat(), execution_id)
        )

        # 6. 更新作业定义中的最后运行状态
        conn.execute(
            "UPDATE scheduled_jobs SET last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?",
            (datetime.now().isoformat(), final_playbook_status, job_id)
        )
        conn.commit()
        return {
            "status": final_playbook_status,
            "target_count": len(device_ids),
            "success_count": total_success,
            "failed_count": total_failed,
            "execution_id": execution_id,
            "summary": "；".join(failure_details[:10]),
        }

    except Exception as e:
        logger.exception(f"Scheduled job {job_id} failed with exception")
        conn.rollback()
        return {"status": "unknown", "execution_id": run_id, "summary": str(e)}
    finally:
        conn.close()

async def notify_job_failure(job, details, *, run_id: str, connection=None) -> str:
    """Enqueue one failed-run notice for users in the job's owning tenant.

    When the scheduler supplies its transaction, the failed execution status
    and its outbox intent commit or roll back together. A standalone caller
    owns a short transaction and receives the key only after it commits.
    """
    from services.monitoring_notification_outbox_service import enqueue_alert_delivery

    tenant_id = str(job.get('tenant_id') or '').strip()
    if not tenant_id:
        raise ValueError('Scheduled job failure notification requires a tenant_id')
    job_id = str(job.get('id') or '').strip()
    normalized_run_id = str(run_id or '').strip()
    if not job_id or not normalized_run_id:
        raise ValueError('Scheduled job failure notification requires job and run IDs')

    alert_title = f"🔴 NetOps 异常告警: {job['name']}"
    severity = "major"
    msg_body = (
        f"任务名称: {job['name']}\n"
        f"执行方式: 定时任务\n"
        f"异常设备数: {len(details)}\n"
        f"----------------------------\n"
        f"详细异常详情:\n" + "\n".join(details[:10])
    )
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    alert = {
        "title": alert_title,
        "object_name": job['name'],
        "ip_address": "N/A",
        "status": "active",
        "severity": severity,
        "message": msg_body,
        "first_occurrence": now,
        "last_occurrence": now,
        "tenant_id": tenant_id,
        "event_kind": "active",
    }

    delivery_key = f"scheduled-job:{job_id}:run:{normalized_run_id}:workspace:active"
    owns_connection = connection is None
    conn = connection or get_db_connection()
    try:
        enqueue_alert_delivery(
            delivery_key=delivery_key,
            channel='workspace',
            payload=alert,
            connection=conn,
        )
        if owns_connection:
            conn.commit()
        return delivery_key
    except Exception:
        if owns_connection:
            conn.rollback()
        raise
    finally:
        if owns_connection:
            conn.close()

def sync_scheduler_jobs(scheduler):
    """
    将数据库中的所有启用任务同步到 APScheduler。
    """
    from apscheduler.triggers.cron import CronTrigger
    
    # 清理旧的动态任务 (以 'dyn_' 开头)
    for s_job in scheduler.get_jobs():
        if s_job.id.startswith('dyn_'):
            scheduler.remove_job(s_job.id)

    conn = get_db_connection()
    try:
        jobs = conn.execute("SELECT * FROM scheduled_jobs WHERE enabled = 1 AND deleted_at IS NULL").fetchall()
        for job in jobs:
            job_id = job['id']
            # APScheduler 运行协程需要特殊的包装
            if job['job_type'] == 'cron' and job['cron_expr']:
                try:
                    scheduler.add_job(
                        run_scheduled_automation_job_sync_wrapper,
                        CronTrigger.from_crontab(job['cron_expr'], timezone=scheduler.timezone),
                        id=f"dyn_{job_id}",
                        args=[job_id],
                        replace_existing=True,
                        # A persistent per-job run claim also enforces one active execution
                        # across scheduler instances; keep the local scheduler consistent.
                        max_instances=1,
                        coalesce=True,
                        misfire_grace_time=300,
                    )
                    logger.info(f"Scheduled cron job: {job['name']} ({job['cron_expr']})")
                except Exception as e:
                    logger.error(f"Failed to schedule job {job['name']}: {e}")
            elif job['job_type'] == 'once' and job['scheduled_at']:
                try:
                    run_dt = datetime.fromisoformat(job['scheduled_at'])
                    if run_dt.tzinfo is None:
                        run_dt = run_dt.replace(tzinfo=scheduler.timezone)
                    if run_dt > datetime.now():
                        scheduler.add_job(
                            run_scheduled_automation_job_sync_wrapper,
                            'date',
                            run_date=run_dt,
                            id=f"dyn_{job_id}",
                            args=[job_id],
                            replace_existing=True
                        )
                        logger.info(f"Scheduled one-time job: {job['name']} at {job['scheduled_at']}")
                except Exception as e:
                    logger.error(f"Failed to schedule one-time job {job['name']}: {e}")
    finally:
        conn.close()

def run_scheduled_automation_job_sync_wrapper(job_id: str):
    """同步包装器，用于 APScheduler 调用协程"""
    from core.scheduler_lock import acquire_scheduler_lock
    lease = acquire_scheduler_lock(f"dyn_{job_id}", expire_seconds=300)
    if lease is None:
        logger.debug(f"Dynamic job {job_id} lock is already held. Skipping.")
        return
    import asyncio
    loop = None
    try:
        with lease:
            # 获取当前运行的事件循环
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(run_scheduled_automation_job(job_id))
    except Exception as e:
        logger.error(f"Error in scheduled job wrapper for {job_id}: {e}")
    finally:
        if loop is not None:
            loop.close()
            asyncio.set_event_loop(None)

# ──────────────────────────────────────────────────────────────────────
# System Platform-managed periodic jobs (Interface, Topology & Endpoints)
# ──────────────────────────────────────────────────────────────────────

def _beijing_now_iso() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def parse_cisco_interfaces(output: str) -> list[dict]:
    try:
        from ntc_templates.parse import parse_output
        res = parse_output(platform='cisco_ios', command='show interfaces', data=output)
        if isinstance(res, list):
            return res
    except Exception as e:
        logger.debug("NTC templates show interfaces parse failed: %s", e)
    return []

def parse_cisco_interfaces_status(output: str) -> list[dict]:
    try:
        from ntc_templates.parse import parse_output
        res = parse_output(platform='cisco_ios', command='show interfaces status', data=output)
        if isinstance(res, list):
            return res
    except Exception as e:
        logger.debug("NTC templates show interfaces status parse failed: %s", e)
    return []


def normalize_collected_interface_status(value: object) -> str:
    """Map vendor status phrases to the CMDB contract: up/down/unknown."""
    text = str(value or '').strip().lower()
    if not text:
        return 'unknown'
    if 'administratively down' in text or text == 'down' or 'down' in text:
        return 'down'
    if text == 'up' or text.endswith(' up') or ' up' in text:
        return 'up'
    return 'unknown'


def normalize_collected_interface_rate(value: object) -> float:
    """Convert NTC/vendor rate strings such as ``10000 Kbit`` to bps."""
    if value in (None, ''):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower().replace(',', '')
    match = re.search(r'([-+]?\d+(?:\.\d+)?)\s*(k|m|g|t)?(?:bit/s|bits/s|bit|bps)?', text)
    if not match:
        return 0.0
    number = float(match.group(1))
    multiplier = {
        'k': 1_000.0,
        'm': 1_000_000.0,
        'g': 1_000_000_000.0,
        't': 1_000_000_000_000.0,
    }.get(match.group(2) or '', 1.0)
    return number * multiplier


def parse_cisco_ip_interface_brief(output: str) -> list[dict]:
    """Parse Cisco ``show ip interface brief`` without relying on TextFSM.

    The command has a stable column contract, but the Status column may be
    either ``up`` or ``administratively down``. Parsing from the first two
    columns and the final Protocol column avoids treating the second word of
    that status as a new field.
    """
    records: list[dict] = []
    for raw_line in str(output or '').splitlines():
        line = raw_line.strip()
        if not line or line.startswith(('Interface', '---', 'Building', 'Router')):
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        name, address = parts[0], parts[1]
        if not re.match(r'^[A-Za-z][A-Za-z0-9./:-]*$', name):
            continue
        protocol = parts[-1]
        # Columns: interface, address, OK?, method, status..., protocol.
        status_text = ' '.join(parts[4:-1])
        records.append({
            'interface': name,
            'ip_address': '' if address.lower() in {'unassigned', 'unset', 'unknown'} else address,
            'admin_status': normalize_collected_interface_status(status_text),
            'oper_status': normalize_collected_interface_status(protocol),
        })
    return records

def parse_huawei_ip_interface_brief(output: str) -> list[dict]:
    items = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.lower().startswith('interface') or 'ip-address' in line.lower() or '---' in line or 'physical' in line.lower():
            continue
        parts = re.split(r'\s+', line)
        if len(parts) >= 4:
            iname = parts[0]
            ip_raw = parts[1]
            admin = parts[2]
            oper = parts[3]
            if ip_raw.lower() in ('unassigned', 'unset', '*'):
                ip_addr = ''
            else:
                ip_addr = ip_raw.split('/')[0]
            items.append({
                'interface': iname,
                'ip_address': ip_addr,
                'status': 'up' if 'up' in admin.lower() else 'down',
                'protocol': 'up' if 'up' in oper.lower() else 'down',
            })
    return items

def parse_generic_ip_interface_brief(output: str) -> list[dict]:
    """Parse IP interface brief outputs for all other vendors (Arista, Juniper, Ruijie, ZTE, Fortinet, etc.)."""
    records: list[dict] = []
    for raw_line in str(output or '').splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith(('interface', '---', 'building', 'router', 'port', 'name')):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        iname = parts[0]
        if not re.match(r'^[A-Za-z][A-Za-z0-9./:-]*$', iname):
            continue
        ip_match = re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b', line)
        ip_addr = ip_match.group(0).split('/')[0] if ip_match else ''
        status = 'up' if 'up' in line.lower() else 'down'
        records.append({
            'interface': iname,
            'ip_address': ip_addr,
            'status': status,
            'protocol': status,
        })
    return records

def parse_huawei_interfaces(output: str) -> list[dict]:
    try:
        from ntc_templates.parse import parse_output
        res = parse_output(platform='huawei_vrp', command='display interface', data=output)
        if isinstance(res, list):
            return res
    except Exception as e:
        logger.debug("NTC templates display interface parse failed: %s", e)
    return []

def parse_cisco_interfaces_regex(output: str) -> list[dict]:
    interfaces = []
    blocks = re.split(r'\n(?=[a-zA-Z0-9\/\.\-\:]+\s+is\s+)', output)
    for block in blocks:
        if not block.strip():
            continue
        first_line = block.splitlines()[0]
        match = re.match(r'^([a-zA-Z0-9\/\.\-\:]+)\s+is\s+([^,]+),\s+line\s+protocol\s+is\s+(\S+)', first_line, re.IGNORECASE)
        if not match:
            continue
        name, admin_state, oper_state = match.groups()
        admin_status = 'up' if 'up' in admin_state.lower() else 'down'
        oper_status = 'up' if 'up' in oper_state.lower() else 'down'
        
        desc_match = re.search(r'Description:\s*(.+)$', block, re.MULTILINE | re.IGNORECASE)
        desc = desc_match.group(1).strip() if desc_match else ''
        
        mac_match = re.search(r'address\s+is\s+([0-9a-fA-F\.\-]{14})', block, re.IGNORECASE)
        mac = mac_match.group(1).replace('.', '').replace('-', '').lower() if mac_match else ''
        
        mtu_match = re.search(r'MTU\s+(\d+)\s+bytes', block, re.IGNORECASE)
        mtu = int(mtu_match.group(1)) if mtu_match else 1500
        
        bw_match = re.search(r'BW\s+(\d+)\s+Kbit', block, re.IGNORECASE)
        speed = float(bw_match.group(1)) * 1000.0 if bw_match else 0.0
        
        duplex = 'auto'
        if 'full-duplex' in block.lower():
            duplex = 'full'
        elif 'half-duplex' in block.lower():
            duplex = 'half'
            
        interfaces.append({
            'interface': name,
            'link_status': admin_status,
            'protocol_status': oper_status,
            'description': desc,
            'address': mac,
            'mtu': mtu,
            'bandwidth': speed,
            'duplex': duplex
        })
    return interfaces

def parse_cisco_interfaces_status_regex(output: str) -> list[dict]:
    entries = []
    for line in output.splitlines():
        line = line.strip()
        if not line or any(k in line.lower() for k in ('port', 'name', 'status', 'vlan', 'duplex', 'speed', 'type', '---')):
            continue
        parts = line.split()
        if len(parts) >= 4:
            port = parts[0]
            vlan = None
            for p in parts[1:]:
                p_lower = p.lower()
                if p_lower in ('trunk', 'routed') or (p.isdigit() and 0 < int(p) < 4096):
                    vlan = p
                    break
            if vlan:
                entries.append({
                    'port': port,
                    'vlan': vlan
                })
    return entries

def parse_huawei_interfaces_regex(output: str) -> list[dict]:
    interfaces = []
    blocks = re.split(r'\n(?=[a-zA-Z0-9\/\.\-\:]+\s+current\s+state\s*:)', output)
    for block in blocks:
        if not block.strip():
            continue
        first_line = block.splitlines()[0]
        match = re.match(r'^([a-zA-Z0-9\/\.\-\:]+)\s+current\s+state\s*:\s*(\S+)', first_line, re.IGNORECASE)
        if not match:
            continue
        name, state = match.groups()
        admin_status = 'up' if 'up' in state.lower() else 'down'
        
        proto_match = re.search(r'Line\s+protocol\s+current\s+state\s*:\s*(\S+)', block, re.IGNORECASE)
        oper_status = 'up' if proto_match and 'up' in proto_match.group(1).lower() else 'down'
        
        desc_match = re.search(r'Description:\s*(.+)$', block, re.MULTILINE | re.IGNORECASE)
        desc = desc_match.group(1).strip() if desc_match else ''
        
        mac_match = re.search(r'Hardware\s+address\s+is\s+([0-9a-fA-F\.\-]{14})', block, re.IGNORECASE)
        mac = mac_match.group(1).replace('.', '').replace('-', '').lower() if mac_match else ''
        
        mtu_match = re.search(r'The\s+Maximum\s+Frame\s+Length\s+is\s+(\d+)|MTU\s+(\d+)', block, re.IGNORECASE)
        mtu = 1500
        if mtu_match:
            mtu = int(mtu_match.group(1) or mtu_match.group(2))
            
        speed = 0.0
        speed_match = re.search(r'Speed\s*:\s*(\d+)\s*(Mb/s|Gb/s|Mbps|Gbps)', block, re.IGNORECASE)
        if speed_match:
            val = float(speed_match.group(1))
            unit = speed_match.group(2).lower()
            if 'g' in unit:
                speed = val * 1e9
            else:
                speed = val * 1e6
                
        duplex = 'auto'
        if 'full' in block.lower():
            duplex = 'full'
        elif 'half' in block.lower():
            duplex = 'half'
            
        interfaces.append({
            'interface': name,
            'link_status': admin_status,
            'protocol_status': oper_status,
            'description': desc,
            'address': mac,
            'mtu': mtu,
            'bandwidth': speed,
            'duplex': duplex
        })
    return interfaces

def parse_arp_table_regex(output: str) -> list[dict]:
    entries = []
    ip_mac_re = re.compile(
        r'\b(?P<ip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b'
        r'\s+(?:-\s+)?'
        r'\b(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}|[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}|[0-9a-fA-F]{12})\b',
        re.IGNORECASE
    )
    for line in output.splitlines():
        m = ip_mac_re.search(line)
        if m:
            ip = m.group('ip')
            mac = m.group('mac').replace('.', '').replace('-', '').lower()
            if ip in ('0.0.0.0', '255.255.255.255') or ip.startswith('169.254.'):
                continue
            parts = line.split()
            intf = ''
            vlan = None
            for p in parts:
                p_lower = p.lower()
                if any(k in p_lower for k in ('ethernet', 'ge', 'xge', 'vl', 'vlanif', 'gi', 'fa', 'eth', 'lo')):
                    intf = p
                elif p.isdigit() and 0 < int(p) < 4096:
                    vlan = int(p)
            entries.append({
                'ip': ip,
                'mac': mac,
                'interface': intf,
                'vlan': vlan
            })
    return entries

def parse_mac_table_regex(output: str) -> list[dict]:
    entries = []
    mac_re = re.compile(
        r'\b(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}|[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}-[0-9a-fA-F]{2}|[0-9a-fA-F]{12})\b',
        re.IGNORECASE
    )
    for line in output.splitlines():
        m = mac_re.search(line)
        if m:
            mac = m.group('mac').replace('.', '').replace('-', '').lower()
            parts = line.split()
            intf = ''
            vlan = None
            entry_type = 'dynamic'
            
            for p in parts:
                if 'static' in p.lower():
                    entry_type = 'static'
                elif 'dynamic' in p.lower():
                    entry_type = 'dynamic'
                    
            for p in parts:
                p_lower = p.lower()
                if any(k in p_lower for k in ('ethernet', 'ge', 'xge', 'gi', 'fa', 'eth', 'po', 'port-channel', 'trunk')):
                    intf = p
                elif p.isdigit() and 0 < int(p) < 4096:
                    vlan = int(p)
                    
            if intf:
                entries.append({
                    'mac': mac,
                    'interface': intf,
                    'vlan': vlan or 1,
                    'type': entry_type
                })
    return entries


def _interface_detail_rows_from_snmp(records: list[dict]) -> list[dict]:
    """Shape IF-MIB rows like the legacy interface-detail parsers."""
    rows = []
    for record in records:
        name = str(record.get('name') or record.get('interface') or '').strip()
        if not name:
            continue
        try:
            speed_bps = float(record.get('speed_mbps') or 0) * 1_000_000
        except (TypeError, ValueError, OverflowError):
            speed_bps = 0.0
        rows.append({
            'interface': name,
            'description': str(record.get('description') or ''),
            'link_status': record.get('admin_status') or 'unknown',
            'protocol_status': record.get('status') or 'unknown',
            'address': str(record.get('mac_address') or ''),
            'mtu': record.get('mtu') or 1500,
            'bandwidth': speed_bps,
            'duplex': 'auto',
        })
    return rows


def _persistable_snmp_interfaces(device_id: str, records: list[dict]) -> list[dict]:
    """Build interface rows when IF-MIB succeeded but CLI enrichment did not."""
    rows = []
    for item in _interface_detail_rows_from_snmp(records):
        rows.append({
            'device_id': device_id,
            'name': item['interface'],
            'description': item['description'],
            'admin_status': normalize_collected_interface_status(item['link_status']),
            'oper_status': normalize_collected_interface_status(item['protocol_status']),
            'primary_ip': None,
            'ip_address': None,
            'is_l3': None,
            'mac_address': item['address'],
            'mtu': item['mtu'],
            'speed': normalize_collected_interface_rate(item['bandwidth']),
            'bandwidth': normalize_collected_interface_rate(item['bandwidth']),
            'duplex': item['duplex'],
            'switchport_mode': None,
            'access_vlan': None,
            '_preserve_switch_attrs': True,
        })
    return rows


def _collect_registry_interfaces(device: dict, *, snmp_interfaces: list[dict] | None = None) -> list[dict]:
    """Collect interface inventory through the published platform actions."""
    from services.platform_registry_service import execute_platform_action

    user = {
        'id': f"scheduler:{device.get('id') or 'unknown'}",
        'username': 'scheduler-collector',
        'role': 'Operator',
        'tenant_id': device.get('tenant_id') or '',
    }
    action_records: dict[str, list[dict]] = {}
    action_codes = (
        ('get_interface_brief', 'get_ip_interfaces')
        if snmp_interfaces
        else ('get_interfaces', 'get_interface_brief', 'get_ip_interfaces')
    )
    for action_code in action_codes:
        try:
            result = execute_platform_action(str(device['id']), action_code, user=user)
        except Exception as exc:
            from drivers.ssh_compat import get_ssh_error_code

            error_code = get_ssh_error_code(str(exc))
            logger.warning(
                "Registry interface action failed device=%s action=%s: %s",
                device.get('hostname') or device.get('id'), action_code,
                error_code or type(exc).__name__,
            )
            # These actions share a transport and credentials. Once the
            # connection itself fails, retrying the remaining actions repeats
            # the same banner/auth/timeout error and delays the sweep.
            if error_code:
                break
            continue
        if result.get('success'):
            action_records[action_code] = result.get('records') or []

    merged: dict[str, dict] = {}

    def merge_record(record: dict, *, source: str) -> None:
        name = str(record.get('interface') or record.get('local_interface') or record.get('name') or '').strip()
        if not name:
            return
        key = normalize_interface_name(name).lower()
        item = merged.setdefault(key, {
            'device_id': device['id'],
            'name': name,
            'description': '',
            'admin_status': 'unknown',
            'oper_status': 'unknown',
            'primary_ip': None,
            'ip_address': None,
            'is_l3': None,
            'mac_address': '',
            'mtu': 1500,
            'speed': 0.0,
            'bandwidth': 0.0,
            'duplex': 'auto',
            'switchport_mode': None if snmp_interfaces else 'l3',
            'access_vlan': None,
        })
        item['name'] = item.get('name') or name
        if source in {'get_interfaces', 'snmp'}:
            item['description'] = str(record.get('description') or item['description'] or '')
            item['mac_address'] = str(record.get('mac_address') or item['mac_address'] or '')
            try:
                mtu = int(record.get('mtu') or 0)
            except (TypeError, ValueError, OverflowError):
                mtu = 0
            if mtu > 0:
                item['mtu'] = mtu
            speed_value = (
                float(record.get('speed_mbps') or 0) * 1_000_000
                if source == 'snmp'
                else record.get('speed')
            )
            rate = normalize_collected_interface_rate(speed_value)
            if rate > 0:
                item['speed'] = rate
                item['bandwidth'] = rate
            if source == 'snmp':
                item['admin_status'] = normalize_collected_interface_status(record.get('admin_status'))
                item['oper_status'] = normalize_collected_interface_status(record.get('status'))
        if source in {'get_interface_brief', 'get_ip_interfaces'}:
            if not snmp_interfaces and record.get('admin_status') not in (None, ''):
                item['admin_status'] = normalize_collected_interface_status(record.get('admin_status'))
            if not snmp_interfaces and record.get('oper_status') not in (None, ''):
                item['oper_status'] = normalize_collected_interface_status(record.get('oper_status'))
        switchport_mode = str(record.get('switchport_mode') or '').strip().lower()
        if switchport_mode:
            item['switchport_mode'] = switchport_mode
        raw_vlan = record.get('access_vlan', record.get('vlan'))
        if raw_vlan not in (None, ''):
            try:
                item['access_vlan'] = int(raw_vlan)
            except (TypeError, ValueError, OverflowError):
                pass
        ip_value = str(record.get('ip_address') or record.get('ip') or '').strip()
        if ip_value:
            item['primary_ip'] = ip_value
            item['ip_address'] = ip_value
            item['is_l3'] = True
            item['switchport_mode'] = 'l3'

    for record in snmp_interfaces or []:
        merge_record(record, source='snmp')
    for action_code, records in action_records.items():
        for record in records:
            merge_record(record, source=action_code)
    for item in merged.values():
        if item['is_l3'] is None and not snmp_interfaces:
            item['is_l3'] = False
            item['switchport_mode'] = 'access'
        item['_preserve_switch_attrs'] = bool(
            snmp_interfaces and not item.get('switchport_mode')
        )
    return list(merged.values())

def sync_topology_and_interfaces_job(
    device_ids: set[str] | None = None,
    *,
    collect_interfaces: bool = True,
):
    """Collect topology LLDP neighbors and optionally the legacy interface snapshot.

    The unified NSOT refresh collects interface facts through
    ``collect_interface_status_for_online_devices`` after this job. It disables
    this legacy interface path so each device is queried once, through the
    domain-aware SNMP-first collector.
    """
    logger.info("[Scheduler Job] Starting sync_topology_and_interfaces_job...")
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
        devices = [dict(row) for row in rows]
    finally:
        conn.close()

    if device_ids is not None:
        devices = [device for device in devices if str(device.get('id') or '') in device_ids]

    if not devices:
        logger.info("[Scheduler Job] No online devices found for interface and topology sync.")
        return _aggregate_topology_device_results([])

    interface_devices = filter_devices(devices, "interface_ip") if collect_interfaces else []
    topology_devices = filter_devices(devices, "lldp")
    topology_device_ids = {str(device.get('id') or '') for device in topology_devices}
    skipped_topology_devices = [
        device for device in devices
        if str(device.get('id') or '') not in topology_device_ids
    ]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from services.topology_service import PLATFORM_MAP
    from netmiko import ConnectHandler
    from drivers.ssh_compat import build_netmiko_compatibility_kwargs
    
    def collect_device_interfaces(device: dict) -> list[dict]:
        if device.get('platform_profile_id'):
            try:
                from services.interface_collection_service import _collect_snmp_interfaces

                snmp_interfaces = _collect_snmp_interfaces(device) or []
            except Exception as exc:
                logger.info(
                    "SNMP interface collection for %s is unavailable (%s); retaining CLI collection",
                    device.get('hostname') or device.get('id'),
                    type(exc).__name__,
                )
                snmp_interfaces = []
            return _collect_registry_interfaces(device, snmp_interfaces=snmp_interfaces or None)

        ip = device.get('ip_address')
        port = int(device.get('management_port') or device.get('port') or 22)
        try:
            from services.interface_collection_service import _collect_snmp_interfaces

            snmp_interfaces = _collect_snmp_interfaces(device) or []
        except Exception as exc:
            logger.info(
                "SNMP interface collection for %s is unavailable (%s); retaining CLI collection",
                device.get('hostname') or device.get('id'),
                type(exc).__name__,
            )
            snmp_interfaces = []

        dev_id = device['id']
        from drivers.ssh_compat import is_ssh_port_open
        if not is_ssh_port_open(ip, port):
            logger.warning("Failed to collect interfaces for device %s: SSH port %s is closed/unreachable", device.get('hostname'), port)
            return _persistable_snmp_interfaces(dev_id, snmp_interfaces) if snmp_interfaces else []

        from core.platform_utils import normalize_device_platform
        platform = normalize_device_platform(device.get('vendor'), device.get('platform'))
        creds = resolve_device_credentials(device)
        username = creds.get('normal_username') or creds.get('username') or ''
        password = creds.get('normal_password') or creds.get('password') or ''
        enable_pw = creds.get('enable_password') or ''
        
        netmiko_device = {
            'device_type': PLATFORM_MAP.get(platform, 'cisco_ios'),
            'host': ip,
            'username': username,
            'password': password,
            'port': int(device.get('management_port') or device.get('port') or 22),
            'fast_cli': True,
        }
        netmiko_device.update(
            build_netmiko_compatibility_kwargs(
                profile=device.get('ssh_algorithm_profile')
            )
        )
        if enable_pw:
            netmiko_device['secret'] = enable_pw

        commands = []
        if 'cisco' in platform:
            commands = (
                ['show interfaces status', 'show ip interface brief']
                if snmp_interfaces
                else ['show interfaces', 'show interfaces status', 'show ip interface brief']
            )
        elif 'huawei' in platform or 'h3c' in platform:
            commands = (
                ['display ip interface brief']
                if snmp_interfaces
                else ['display interface', 'display ip interface brief']
            )
        elif 'juniper' in platform:
            commands = (
                ['show interfaces terse']
                if snmp_interfaces
                else ['show interfaces', 'show interfaces terse']
            )
        else:
            commands = (
                ['show ip interface brief']
                if snmp_interfaces
                else ['show interfaces', 'show ip interface brief']
            )

        try:
            with limited_connect_handler(device, ConnectHandler, **netmiko_device) as client:
                if enable_pw:
                    try:
                        client.enable()
                    except Exception:
                        pass
                
                outputs = {}
                for cmd in commands:
                    output = client.send_command(cmd, use_textfsm=False)
                    outputs[cmd] = output
                
                parsed_interfaces = []
                if 'cisco' in platform:
                    show_int_output = outputs.get('show interfaces', '')
                    parsed_show_int = _interface_detail_rows_from_snmp(snmp_interfaces) if snmp_interfaces else parse_cisco_interfaces(show_int_output)
                    if not parsed_show_int and not snmp_interfaces:
                        parsed_show_int = parse_cisco_interfaces_regex(show_int_output)
                        
                    show_status_output = outputs.get('show interfaces status', '')
                    parsed_show_status = parse_cisco_interfaces_status(show_status_output)
                    if not parsed_show_status:
                        parsed_show_status = parse_cisco_interfaces_status_regex(show_status_output)

                    parsed_ip_brief = parse_cisco_ip_interface_brief(outputs.get('show ip interface brief', ''))
                    ip_brief_available = bool(parsed_ip_brief)
                    ip_by_name = {
                        normalize_interface_name(item.get('interface')).lower(): item
                        for item in parsed_ip_brief
                        if item.get('interface')
                    }
                        
                    status_by_name = {normalize_interface_name(x.get('port')).lower(): x for x in parsed_show_status}
                    for item in parsed_show_int:
                        iname = item.get('interface')
                        norm_iname = normalize_interface_name(iname).lower()
                        status_item = status_by_name.get(norm_iname, {})
                        
                        vlan_val = status_item.get('vlan')
                        mode = 'access'
                        access_vlan = None
                        if vlan_val:
                            if 'trunk' in str(vlan_val).lower():
                                mode = 'trunk'
                            elif str(vlan_val).isdigit():
                                mode = 'access'
                                access_vlan = int(vlan_val)
                                
                        parsed_interfaces.append({
                            'device_id': dev_id,
                            'name': iname,
                            'description': item.get('description', ''),
                            'admin_status': normalize_collected_interface_status(item.get('link_status', 'down')),
                            'oper_status': normalize_collected_interface_status(item.get('protocol_status', 'down')),
                            # ``None`` means the command returned no usable
                            # rows, so the DB writer can retain the last
                            # known IP instead of erasing it on a transient
                            # command/parser failure. An empty string is a
                            # real result for an unassigned interface.
                            'primary_ip': (ip_by_name.get(norm_iname) or {}).get('ip_address', '') if ip_brief_available else None,
                            'ip_address': (ip_by_name.get(norm_iname) or {}).get('ip_address', '') if ip_brief_available else None,
                            'is_l3': bool((ip_by_name.get(norm_iname) or {}).get('ip_address')) if ip_brief_available else None,
                            'mac_address': item.get('address', ''),
                            'mtu': item.get('mtu', 1500),
                            'speed': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'bandwidth': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'duplex': item.get('duplex', 'auto'),
                            'switchport_mode': mode if status_item or not snmp_interfaces else None,
                            'access_vlan': access_vlan,
                            '_preserve_switch_attrs': bool(snmp_interfaces and not status_item),
                        })
                elif 'huawei' in platform or 'h3c' in platform:
                    disp_int_output = outputs.get('display interface', '')
                    parsed_disp_int = _interface_detail_rows_from_snmp(snmp_interfaces) if snmp_interfaces else parse_huawei_interfaces(disp_int_output)
                    if not parsed_disp_int and not snmp_interfaces:
                        parsed_disp_int = parse_huawei_interfaces_regex(disp_int_output)

                    disp_ip_brief_output = outputs.get('display ip interface brief', '')
                    parsed_ip_brief = parse_huawei_ip_interface_brief(disp_ip_brief_output)
                    ip_brief_available = bool(parsed_ip_brief)
                    ip_by_name = {
                        normalize_interface_name(item.get('interface')).lower(): item
                        for item in parsed_ip_brief
                        if item.get('interface')
                    }
                    
                    seen_names = set()
                    for item in parsed_disp_int:
                        iname = item.get('interface')
                        if not iname:
                            continue
                        norm_iname = normalize_interface_name(iname).lower()
                        seen_names.add(norm_iname)
                        ip_info = ip_by_name.get(norm_iname, {})
                        ip_addr = ip_info.get('ip_address', '') if ip_brief_available else None
                        
                        parsed_interfaces.append({
                            'device_id': dev_id,
                            'name': iname,
                            'description': item.get('description', ''),
                            'admin_status': normalize_collected_interface_status(item.get('link_status', 'down')),
                            'oper_status': normalize_collected_interface_status(item.get('protocol_status', 'down')),
                            'primary_ip': ip_addr,
                            'ip_address': ip_addr,
                            'is_l3': bool(ip_addr) if ip_brief_available else None,
                            'mac_address': item.get('address', ''),
                            'mtu': item.get('mtu', 1500),
                            'speed': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'bandwidth': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'duplex': item.get('duplex', 'auto'),
                            'switchport_mode': ('l3' if ip_addr else None) if snmp_interfaces else ('l3' if ip_addr else 'access'),
                            'access_vlan': None,
                            '_preserve_switch_attrs': bool(snmp_interfaces and not ip_addr),
                        })

                    if ip_brief_available:
                        for norm_name, ip_item in ip_by_name.items():
                            if norm_name not in seen_names and ip_item.get('interface'):
                                iname = ip_item.get('interface')
                                ip_addr = ip_item.get('ip_address', '')
                                parsed_interfaces.append({
                                    'device_id': dev_id,
                                    'name': iname,
                                    'description': '',
                                    'admin_status': normalize_collected_interface_status(ip_item.get('status', 'up')),
                                    'oper_status': normalize_collected_interface_status(ip_item.get('protocol', 'up')),
                                    'primary_ip': ip_addr,
                                    'ip_address': ip_addr,
                                    'is_l3': True,
                                    'mac_address': '',
                                    'mtu': 1500,
                                    'speed': 0.0,
                                    'bandwidth': 0.0,
                                    'duplex': 'auto',
                                    'switchport_mode': 'l3',
                                    'access_vlan': None,
                                    '_preserve_switch_attrs': False,
                                })
                else:
                    show_int_output = outputs.get(commands[0], '')
                    parsed_show_int = _interface_detail_rows_from_snmp(snmp_interfaces) if snmp_interfaces else parse_cisco_interfaces_regex(show_int_output)
                    show_ip_output = outputs.get(commands[-1], '') if snmp_interfaces else (outputs.get(commands[1], '') if len(commands) > 1 else '')
                    parsed_ip_brief = parse_generic_ip_interface_brief(show_ip_output)
                    ip_brief_available = bool(parsed_ip_brief)
                    ip_by_name = {
                        normalize_interface_name(item.get('interface')).lower(): item
                        for item in parsed_ip_brief
                        if item.get('interface')
                    }

                    seen_names = set()
                    for item in parsed_show_int:
                        iname = item.get('interface')
                        if not iname:
                            continue
                        norm_iname = normalize_interface_name(iname).lower()
                        seen_names.add(norm_iname)
                        ip_info = ip_by_name.get(norm_iname, {})
                        ip_addr = ip_info.get('ip_address', '') if ip_brief_available else None

                        parsed_interfaces.append({
                            'device_id': dev_id,
                            'name': iname,
                            'description': item.get('description', ''),
                            'admin_status': normalize_collected_interface_status(item.get('link_status', 'down')),
                            'oper_status': normalize_collected_interface_status(item.get('protocol_status', 'down')),
                            'primary_ip': ip_addr,
                            'ip_address': ip_addr,
                            'is_l3': bool(ip_addr) if ip_brief_available else None,
                            'mac_address': item.get('address', ''),
                            'mtu': item.get('mtu', 1500),
                            'speed': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'bandwidth': normalize_collected_interface_rate(item.get('bandwidth', 0.0)),
                            'duplex': item.get('duplex', 'auto'),
                            'switchport_mode': ('l3' if ip_addr else None) if snmp_interfaces else ('l3' if ip_addr else 'access'),
                            'access_vlan': None,
                            '_preserve_switch_attrs': bool(snmp_interfaces and not ip_addr),
                        })

                    if ip_brief_available:
                        for norm_name, ip_item in ip_by_name.items():
                            if norm_name not in seen_names and ip_item.get('interface'):
                                iname = ip_item.get('interface')
                                ip_addr = ip_item.get('ip_address', '')
                                parsed_interfaces.append({
                                    'device_id': dev_id,
                                    'name': iname,
                                    'description': '',
                                    'admin_status': normalize_collected_interface_status(ip_item.get('status', 'up')),
                                    'oper_status': normalize_collected_interface_status(ip_item.get('protocol', 'up')),
                                    'primary_ip': ip_addr,
                                    'ip_address': ip_addr,
                                    'is_l3': True,
                                    'mac_address': '',
                                    'mtu': 1500,
                                    'speed': 0.0,
                                    'bandwidth': 0.0,
                                    'duplex': 'auto',
                                    'switchport_mode': 'l3',
                                    'access_vlan': None,
                                    '_preserve_switch_attrs': False,
                                })
                return parsed_interfaces
        except Exception as e:
            logger.error("Failed to collect interfaces for device %s: %s", device.get('hostname'), e)
            return _persistable_snmp_interfaces(dev_id, snmp_interfaces) if snmp_interfaces else []

    # Collect interfaces in parallel
    all_interfaces = []
    if interface_devices:
        workers = min(5, len(interface_devices))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(collect_device_interfaces, dev) for dev in interface_devices]
            for f in as_completed(futures):
                all_interfaces.extend(f.result())

    # Write to database sequentially
    if all_interfaces:
        db_conn = get_db_connection()
        try:
            existing_rows = db_conn.execute(
                "SELECT id, device_id, interface_name FROM interfaces"
            ).fetchall()
            existing_by_name = {}
            for row in existing_rows:
                row_device_id = row['device_id']
                normalized_name = normalize_interface_name(row['interface_name']).lower()
                if normalized_name:
                    existing_by_name[(row_device_id, normalized_name)] = row['id']

            for iface in all_interfaces:
                normalized_name = normalize_interface_name(iface['name']).lower()
                existing_id = existing_by_name.get((iface['device_id'], normalized_name))
                values = (
                    iface['description'], iface['admin_status'], iface['oper_status'],
                    iface['mac_address'], iface['mtu'], iface['speed'], iface['bandwidth'], iface['duplex'],
                    iface['switchport_mode'], iface['access_vlan'],
                    iface.get('primary_ip'), iface.get('ip_address'),
                    None if iface.get('is_l3') is None else bool(iface.get('is_l3')),
                )
                if existing_id:
                    if iface.get('_preserve_switch_attrs'):
                        db_conn.execute('''
                            UPDATE interfaces SET
                                description = ?, admin_status = ?, oper_status = ?,
                                mac_address = COALESCE(NULLIF(?, ''), mac_address),
                                mtu = COALESCE(NULLIF(?, 0), mtu),
                                speed = COALESCE(NULLIF(?, 0), speed),
                                bandwidth = COALESCE(NULLIF(?, 0), bandwidth),
                                duplex = COALESCE(NULLIF(NULLIF(?, ''), 'auto'), duplex),
                                switchport_mode = COALESCE(?, switchport_mode),
                                access_vlan = COALESCE(?, access_vlan),
                                primary_ip = COALESCE(?, primary_ip),
                                ip_address = COALESCE(?, ip_address), is_l3 = COALESCE(?, is_l3)
                            WHERE id = ?
                        ''', values + (existing_id,))
                    else:
                        db_conn.execute('''
                            UPDATE interfaces SET
                                description = ?, admin_status = ?, oper_status = ?,
                                mac_address = COALESCE(NULLIF(?, ''), mac_address),
                                mtu = COALESCE(NULLIF(?, 0), mtu),
                                speed = COALESCE(NULLIF(?, 0), speed),
                                bandwidth = COALESCE(NULLIF(?, 0), bandwidth),
                                duplex = COALESCE(NULLIF(NULLIF(?, ''), 'auto'), duplex),
                                switchport_mode = ?, access_vlan = ?, primary_ip = COALESCE(?, primary_ip),
                                ip_address = COALESCE(?, ip_address), is_l3 = COALESCE(?, is_l3)
                            WHERE id = ?
                        ''', values + (existing_id,))
                else:
                    new_id = f"intf-{uuid.uuid4().hex[:12]}"
                    # Preserve unknown switch mode and nullable VLAN/L3 fields.
                    # Converting None to an empty string breaks PostgreSQL's
                    # integer and boolean columns and invents SNMP-only facts.
                    insert_values = tuple(
                        value if value is not None or index in {8, 9, 12} else ''
                        for index, value in enumerate(values)
                    )
                    db_conn.execute('''
                        INSERT INTO interfaces (
                            id, device_id, interface_name, description, admin_status, oper_status,
                            mac_address, mtu, speed, bandwidth, duplex, interface_type, switchport_mode,
                            access_vlan, primary_ip, ip_address, is_l3
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'physical', ?, ?, ?, ?, ?)
                    ''', (
                        new_id, iface['device_id'], iface['name'],
                        *insert_values
                    ))
                    existing_by_name[(iface['device_id'], normalized_name)] = new_id
            db_conn.commit()
            logger.info("Successfully updated %d interfaces in DB.", len(all_interfaces))
        except Exception as db_err:
            logger.error("Failed to write interfaces to DB: %s", db_err)
        finally:
            db_conn.close()

    # Collect topology neighbors
    from services.topology_service import discover_lldp_neighbors, rebuild_links_from_observations
    async def run_discovery():
        # Every device replaces only its observations. Rebuild the canonical
        # graph exactly once after the batch to avoid concurrent delete/insert
        # races and transient partial topologies.
        return await _run_topology_discovery_batch(
            topology_devices,
            skipped_topology_devices,
            discover_lldp_neighbors,
            rebuild_links_from_observations,
        )
        
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(run_discovery())
        summary = _pending_topology_summary(topology_devices, skipped_topology_devices)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        summary = loop.run_until_complete(run_discovery())
        loop.close()
    
    logger.info("[Scheduler Job] sync_topology_and_interfaces_job completed.")
    return summary

def poll_endpoints_job():
    """Re-index cached ARP/MAC data without opening another device session.

    The 5-minute endpoint collector is the single network source for ARP and
    MAC snapshots.  This job remains as a cheap projection step for backward
    compatibility with the scheduler catalog.
    """
    logger.info("[Scheduler Job] Starting poll_endpoints_job (cached projection only)...")
    try:
        from services.endpoint_tracker_service import track_and_locate_endpoints
        track_and_locate_endpoints()
    except Exception as exc:
        logger.error("Failed to execute cached endpoint localization: %s", exc)
    logger.info("[Scheduler Job] poll_endpoints_job completed (no device collection).")
    return
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
        devices = [dict(row) for row in rows]
    finally:
        conn.close()
        
    if not devices:
        logger.info("[Scheduler Job] No online devices found for endpoint polling.")
        return

    l3_roles = {'router', 'gateway', 'core', 'dist', 'aggregation', 'l3switch'}
    l3_devices = [d for d in devices if (d.get('role') or '').lower().strip() in l3_roles]
    
    mac_excluded_roles = {'router', 'firewall', 'gateway', 'server', 'linux', 'windows'}
    l2_devices = [d for d in devices if (d.get('role') or '').lower().strip() not in mac_excluded_roles]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from services.topology_service import PLATFORM_MAP
    from netmiko import ConnectHandler
    from drivers.ssh_compat import build_netmiko_compatibility_kwargs
    
    def collect_device_arp(device: dict) -> list[dict]:
        ip = device.get('ip_address')
        port = int(device.get('management_port') or device.get('port') or 22)
        from drivers.ssh_compat import is_ssh_port_open
        if not is_ssh_port_open(ip, port):
            logger.warning("Failed to collect ARP for device %s: SSH port %s is closed/unreachable", device.get('hostname'), port)
            return []

        dev_id = device['id']
        from core.platform_utils import normalize_device_platform
        platform = normalize_device_platform(device.get('vendor'), device.get('platform'))
        creds = resolve_device_credentials(device)
        username = creds.get('normal_username') or creds.get('username') or ''
        password = creds.get('normal_password') or creds.get('password') or ''
        enable_pw = creds.get('enable_password') or ''
        
        netmiko_device = {
            'device_type': PLATFORM_MAP.get(platform, 'cisco_ios'),
            'host': ip,
            'username': username,
            'password': password,
            'port': int(device.get('management_port') or device.get('port') or 22),
            'fast_cli': True,
        }
        netmiko_device.update(
            build_netmiko_compatibility_kwargs(
                profile=device.get('ssh_algorithm_profile')
            )
        )
        if enable_pw:
            netmiko_device['secret'] = enable_pw
            
        cmd = 'display arp all' if 'huawei' in platform or 'h3c' in platform else 'show ip arp'
        try:
            with limited_connect_handler(device, ConnectHandler, **netmiko_device) as client:
                if enable_pw:
                    try:
                        client.enable()
                    except Exception:
                        pass
                output = client.send_command(cmd, use_textfsm=False)
                parsed_arp = parse_arp_table_regex(output)
                for item in parsed_arp:
                    item['device_id'] = dev_id
                    if not item.get('vlan'):
                        from services.vlan_discovery_service import parse_vlan_id_from_interface
                        item['vlan'] = parse_vlan_id_from_interface(item.get('interface'))
                return parsed_arp
        except Exception as e:
            logger.error("Failed to collect ARP for device %s: %s", device.get('hostname'), e)
            return []

    def collect_device_mac(device: dict) -> list[dict]:
        ip = device.get('ip_address')
        port = int(device.get('management_port') or device.get('port') or 22)

        try:
            from services.vault_service import resolve_collector_credentials
            from services.snmp_service import collect_bridge_mac_table

            snmp_credentials = (resolve_collector_credentials(device).get('snmp') or {})
            snmp_version = str(snmp_credentials.get('version') or '2c').strip()
            snmp_is_v3 = snmp_version.casefold() in {'3', 'v3', 'snmpv3'}
            snmp_profile = dict(snmp_credentials) if snmp_is_v3 else str(snmp_credentials.get('community') or '')
            snmp_ip = str(snmp_credentials.get('server') or ip or '').strip()
            try:
                snmp_port = int(snmp_credentials.get('port') or 161)
            except (TypeError, ValueError, OverflowError):
                snmp_port = 161

            if (
                is_snmp_collection_enabled(device)
                and snmp_credentials.get('configured')
                and snmp_ip
                and (snmp_is_v3 or snmp_profile)
            ):
                snmp_records = asyncio.run(collect_bridge_mac_table(
                    snmp_ip,
                    snmp_profile,
                    snmp_port,
                    version=snmp_version,
                ))
                if not isinstance(snmp_records, list) or not snmp_records:
                    raise RuntimeError('SNMP bridge FDB helper returned no complete rows')

                parsed_snmp_records = []
                for record in snmp_records:
                    if not isinstance(record, dict):
                        raise RuntimeError('SNMP bridge FDB helper returned a malformed row')
                    mac_hex = re.sub(r'[^0-9a-fA-F]', '', str(record.get('mac') or ''))
                    interface = str(record.get('port') or record.get('interface') or '').strip()
                    try:
                        vlan = int(record.get('vlan'))
                    except (TypeError, ValueError, OverflowError) as exc:
                        raise RuntimeError('SNMP bridge FDB row has an invalid VLAN') from exc
                    entry_type = str(record.get('type') or '').strip().lower()
                    if len(mac_hex) != 12 or not interface or not 1 <= vlan <= 4094 or not entry_type:
                        raise RuntimeError('SNMP bridge FDB helper returned an incomplete row')
                    mac = ':'.join(mac_hex[index:index + 2] for index in range(0, 12, 2)).lower()
                    parsed_snmp_records.append({
                        'device_id': device['id'],
                        'mac': mac,
                        'interface': interface,
                        'vlan': vlan,
                        'type': entry_type,
                    })
                return parsed_snmp_records
        except Exception as exc:
            logger.info(
                "SNMP MAC/FDB collection for %s is unavailable (%s); falling back to CLI",
                device.get('hostname') or device.get('id'),
                type(exc).__name__,
            )

        from drivers.ssh_compat import is_ssh_port_open
        if not is_ssh_port_open(ip, port):
            logger.warning("Failed to collect MAC for device %s: SSH port %s is closed/unreachable", device.get('hostname'), port)
            return []

        dev_id = device['id']
        from core.platform_utils import normalize_device_platform
        platform = normalize_device_platform(device.get('vendor'), device.get('platform'))
        creds = resolve_device_credentials(device)
        username = creds.get('normal_username') or creds.get('username') or ''
        password = creds.get('normal_password') or creds.get('password') or ''
        enable_pw = creds.get('enable_password') or ''
        
        netmiko_device = {
            'device_type': PLATFORM_MAP.get(platform, 'cisco_ios'),
            'host': ip,
            'username': username,
            'password': password,
            'port': int(device.get('management_port') or device.get('port') or 22),
            'fast_cli': True,
        }
        netmiko_device.update(
            build_netmiko_compatibility_kwargs(
                profile=device.get('ssh_algorithm_profile')
            )
        )
        if enable_pw:
            netmiko_device['secret'] = enable_pw
            
        cmd = 'display mac-address' if 'huawei' in platform or 'h3c' in platform else 'show mac address-table'
        try:
            with limited_connect_handler(device, ConnectHandler, **netmiko_device) as client:
                if enable_pw:
                    try:
                        client.enable()
                    except Exception:
                        pass
                output = client.send_command(cmd, use_textfsm=False)
                parsed_mac = parse_mac_table_regex(output)
                for item in parsed_mac:
                    item['device_id'] = dev_id
                return parsed_mac
        except Exception as e:
            logger.error("Failed to collect MAC for device %s: %s", device.get('hostname'), e)
            return []

    all_arp = []
    if l3_devices:
        workers = min(5, len(l3_devices))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(collect_device_arp, dev) for dev in l3_devices]
            for f in as_completed(futures):
                all_arp.extend(f.result())

    all_mac = []
    if l2_devices:
        workers = min(5, len(l2_devices))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(collect_device_mac, dev) for dev in l2_devices]
            for f in as_completed(futures):
                all_mac.extend(f.result())

    # Write to DB sequentially
    db_conn = get_db_connection()
    try:
        last_update = _beijing_now_iso()
        if all_arp:
            for item in all_arp:
                uid = f"{item['device_id']}_{item['ip']}_{item['mac']}"
                db_conn.execute('''
                    INSERT INTO arp_table (id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        interface_name = excluded.interface_name,
                        vlan_id = excluded.vlan_id,
                        last_updated = excluded.last_updated
                ''', (uid, item['device_id'], item['ip'], item['mac'], item['interface'], item['vlan'], last_update))
                
        if all_mac:
            for item in all_mac:
                uid = f"{item['device_id']}_{item['mac']}_{item['interface']}_{item['vlan']}"
                db_conn.execute('''
                    INSERT INTO mac_table (id, device_id, mac_address, interface_name, vlan_id, entry_type, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        entry_type = excluded.entry_type,
                        last_updated = excluded.last_updated
                ''', (uid, item['device_id'], item['mac'], item['interface'], item['vlan'], item['type'], last_update))
        db_conn.commit()
        logger.info("Successfully updated raw ARP/MAC cache in DB.")
    except Exception as db_err:
        logger.error("Failed to write ARP/MAC to DB: %s", db_err)
    finally:
        db_conn.close()

    # Call track_and_locate_endpoints()
    from services.endpoint_tracker_service import track_and_locate_endpoints
    try:
        track_and_locate_endpoints()
    except Exception as e:
        logger.error("Failed to execute track_and_locate_endpoints: %s", e)
        
    logger.info("[Scheduler Job] poll_endpoints_job completed.")


def _routing_record_value(record: dict, *names: str):
    """Read TextFSM fields independent of template key casing."""
    if not isinstance(record, dict):
        return ''
    normalized = {str(key).lower(): value for key, value in record.items()}
    for name in names:
        value = normalized.get(name.lower())
        if value not in (None, ''):
            return value
    return ''


def _bgp_route_identity(item: dict) -> tuple[str, ...]:
    """Return the stable identity of one BGP path in the fact table.

    A device can expose more than one path for the same prefix and next hop.
    The previous key omitted path-selection fields, so a best and a backup
    path with identical attributes collided and rolled back the entire batch.
    Keep the path flags in the identity while collapsing exact duplicates.
    """
    values = []
    for field in (
        'device_id', 'vrf_name', 'prefix', 'next_hop', 'metric',
        'loc_pref', 'weight', 'as_path', 'local_as', 'is_best', 'is_active',
    ):
        value = item.get(field)
        values.append('' if value is None else str(value))
    return tuple(values)


def _persist_routing_neighbor_results(db_conn, results: list[dict], last_update: str) -> dict[str, int]:
    """Replace only protocol facts collected successfully in this run.

    A failed device collection must not erase the last known neighbors for
    every device.  Successful empty protocol results still replace that
    device/protocol, because an explicit empty adjacency is a valid fact.
    """
    updated_devices: set[str] = set()
    updated_protocols: set[tuple[str, str]] = set()
    inserted = 0
    for result in results:
        if not result.get('success'):
            continue
        device_id = str(result.get('device_id') or '').strip()
        protocols = {
            str(protocol or '').strip().lower()
            for protocol in (result.get('protocols') or [])
            if str(protocol or '').strip()
        }
        if not device_id or not protocols:
            continue
        updated_devices.add(device_id)
        for protocol in protocols:
            updated_protocols.add((device_id, protocol))
            db_conn.execute(
                "DELETE FROM routing_neighbors WHERE device_id = ? AND LOWER(protocol) = ?",
                (device_id, protocol),
            )
        for item in result.get('neighbors') or []:
            neighbor_ip = str(item.get('neighbor_ip') or '').strip()
            neighbor_id = str(item.get('neighbor_id') or '').strip()
            local_interface = str(item.get('local_interface') or '').strip()
            protocol = str(item.get('protocol') or '').strip().lower()
            if not protocol or protocol not in protocols:
                continue
            uid = f"{device_id}_{protocol}_{neighbor_ip or neighbor_id}_{local_interface}"
            db_conn.execute('''
                INSERT INTO routing_neighbors (
                    id, device_id, protocol, neighbor_id, neighbor_ip, local_interface, state, uptime, local_as, remote_as, area_id, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                uid,
                device_id,
                protocol,
                neighbor_id,
                neighbor_ip,
                local_interface,
                item.get('state') or '',
                item.get('uptime') or '',
                item.get('local_as', 0),
                item.get('remote_as', 0),
                item.get('area_id') or '',
                last_update,
            ))
            inserted += 1
    db_conn.commit()
    return {
        'updated_devices': len(updated_devices),
        'updated_protocols': len(updated_protocols),
        'inserted_neighbors': inserted,
    }


def sync_routing_neighbors_job(
    device_ids: set[str] | None = None,
    *,
    disabled_protocols: set[str] | None = None,
    explicit_protocols: set[str] | None = None,
):
    """Collect dynamic routing neighbors using policy plus route evidence.

    Route collection runs immediately before this job in the unified refresh.
    Route tables and BGP state are enabled by default for L3 routing roles.
    Route evidence can then promote the other dynamic protocols unless the
    operator explicitly disables that protocol.
    """
    logger.info("[Scheduler Job] Starting sync_routing_neighbors_job...")
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
        devices = [dict(row) for row in rows]
        route_protocol_rows = conn.execute(
            """
            SELECT DISTINCT device_id, protocol
            FROM route_table
            """
        ).fetchall() if explicit_protocols is None else []
    finally:
        conn.close()

    if device_ids is not None:
        devices = [device for device in devices if str(device.get('id') or '') in device_ids]

    if not devices:
        logger.info("[Scheduler Job] No online devices found for routing neighbors sync.")
        return {"target_count": 0, "updated_devices": 0, "failed_devices": 0, "collected_protocols": []}

    _L3_ROLES = {'router', 'gateway', 'core', 'dist', 'distribution', 'aggregation', 'l3switch', 'firewall', 'load-balancer'}
    protocol_aliases = {
        'o': 'ospf', 'ospf': 'ospf', 'b': 'bgp', 'bgp': 'bgp',
        'ebgp': 'bgp', 'ibgp': 'bgp',
        'd': 'eigrp', 'eigrp': 'eigrp', 'i': 'isis', 'isis': 'isis',
        'r': 'rip', 'rip': 'rip',
    }
    route_protocols_by_device: dict[str, set[str]] = {}
    for row in route_protocol_rows:
        device_id = str(row['device_id'] or '')
        protocol = str(row['protocol'] or '').strip().lower()
        if device_id and protocol:
            canonical = protocol_aliases.get(protocol, protocol)
            if canonical in {'bgp', 'ospf', 'eigrp', 'isis', 'rip'}:
                route_protocols_by_device.setdefault(device_id, set()).add(canonical)

    l3_devices = []
    enabled_categories: dict[str, list[str]] = {}
    policy_override_categories: dict[str, set[str]] = {}
    auto_protocol_devices: dict[str, list[str]] = {}
    disabled = {str(protocol).strip().lower() for protocol in (disabled_protocols or set())}
    protocol_order = ('bgp', 'ospf', 'eigrp', 'isis', 'rip')
    if explicit_protocols is None:
        dynamic_protocols = tuple(protocol for protocol in protocol_order if protocol not in disabled)
    else:
        requested_protocols = {str(protocol).strip().lower() for protocol in explicit_protocols}
        invalid_protocols = requested_protocols - set(protocol_order)
        if invalid_protocols or not requested_protocols:
            raise ValueError("Explicit routing collector selection is invalid")
        dynamic_protocols = tuple(protocol for protocol in protocol_order if protocol in requested_protocols)
    for device in devices:
        if explicit_protocols is not None:
            if normalize_device_role(device.get('role')) not in _L3_ROLES:
                continue
            device_id = str(device.get('id') or '')
            categories = list(dynamic_protocols)
            l3_devices.append(device)
            enabled_categories[device_id] = categories
            policy_override_categories[device_id] = set(categories)
            continue
        configured_l3_collection = should_collect(device, 'routes') or any(
            should_collect(device, protocol) for protocol in dynamic_protocols
        )
        if normalize_device_role(device.get('role')) not in _L3_ROLES and not configured_l3_collection:
            continue

        categories: list[str] = []
        device_id = str(device.get('id') or '')
        for protocol in dynamic_protocols:
            enabled = should_collect(device, protocol)
            explicit = explicit_collector_override(device, protocol)
            auto_enabled = (
                should_collect(device, 'routes')
                and
                not enabled
                and explicit is not False
                and protocol in route_protocols_by_device.get(device_id, set())
            )
            if enabled or auto_enabled:
                categories.append(protocol)
            if auto_enabled:
                policy_override_categories.setdefault(device_id, set()).add(protocol)
                label = device.get('hostname') or device.get('ip_address') or device_id
                auto_protocol_devices.setdefault(label, []).append(protocol)

        if categories:
            l3_devices.append(device)
            enabled_categories[str(device['id'])] = categories

    if auto_protocol_devices:
        logger.info(
            "[Scheduler Job] Auto-enabled routing neighbor discovery from route evidence: %s",
            ', '.join(
                f"{device}({','.join(sorted(protocols))})"
                for device, protocols in sorted(auto_protocol_devices.items())
            ),
        )

    if not l3_devices:
        logger.info("[Scheduler Job] No eligible L3 routing devices found.")
        return {"target_count": 0, "updated_devices": 0, "failed_devices": 0, "collected_protocols": []}

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from services.operational_data_service import collect_operational_data

    workers = min(5, len(l3_devices))
    collection_results: list[dict] = []

    def collect_neighbors(dev: dict) -> dict:
        dev_id = str(dev.get('id') or '')
        categories = enabled_categories.get(dev_id, [])
        base_result = {
            'device_id': dev_id,
            'success': False,
            'protocols': [],
            'snmp_protocols': [],
            'neighbors': [],
        }
        if not categories:
            return base_result

        neighbors: list[dict] = []
        successful_protocols: set[str] = set()
        successful_snmp_protocols: set[str] = set()
        cli_categories: list[str] = []

        snmp_credentials = {}
        try:
            from services.vault_service import resolve_collector_credentials

            snmp_credentials = (resolve_collector_credentials(dev).get('snmp') or {})
        except Exception as exc:
            logger.info(
                "SNMP routing credentials for %s are unavailable (%s); using protocol-specific CLI fallback",
                dev.get('hostname') or dev_id,
                type(exc).__name__,
            )

        snmp_ip = str(snmp_credentials.get('server') or dev.get('ip_address') or '').strip()
        snmp_version = str(snmp_credentials.get('version') or '2c').strip()
        snmp_is_v3 = snmp_version.casefold() in {'3', 'v3', 'snmpv3'}
        snmp_profile = dict(snmp_credentials) if snmp_is_v3 else str(snmp_credentials.get('community') or '')
        try:
            snmp_port = int(snmp_credentials.get('port') or 161)
        except (TypeError, ValueError, OverflowError):
            snmp_port = 161
        snmp_configured = bool(
            is_snmp_collection_enabled(dev)
            and snmp_credentials.get('configured')
            and snmp_ip
            and (snmp_is_v3 or snmp_profile)
        )

        snmp_protocols = {'bgp', 'ospf', 'isis', 'rip'}
        for protocol in categories:
            can_try_snmp = protocol in snmp_protocols
            if protocol == 'eigrp':
                from core.platform_utils import normalize_device_platform
                normalized_platform = normalize_device_platform(
                    str(dev.get('vendor') or ''), str(dev.get('platform') or ''),
                )
                # CISCO-EIGRP-MIB is a Cisco enterprise MIB; other vendors
                # keep their platform-specific CLI fallback.
                can_try_snmp = normalized_platform.startswith('cisco_')
            if not can_try_snmp or not snmp_configured:
                cli_categories.append(protocol)
                continue

            protocol_variants = ('ospf', 'ospfv3') if protocol == 'ospf' else (protocol,)
            variant_records: list[dict] = []
            failed_variants: list[str] = []
            successful_variants: set[str] = set()
            for variant in protocol_variants:
                try:
                    from services.snmp_service import collect_snmp_routing_neighbors

                    records = asyncio.run(collect_snmp_routing_neighbors(
                        snmp_ip,
                        snmp_profile,
                        variant,
                        snmp_port,
                        version=snmp_version,
                        **({'platform': str(dev.get('platform') or dev.get('vendor') or '')}
                           if variant == 'bgp' else {}),
                    ))
                    if not isinstance(records, list):
                        raise RuntimeError('SNMP routing-neighbor helper returned an invalid result')
                    collection_status = str(getattr(records, 'collection_status', 'success') or 'success')
                    if collection_status not in {'success', 'no_neighbors'}:
                        raise RuntimeError('SNMP routing-neighbor helper returned an incomplete result')
                    if not records and collection_status != 'no_neighbors':
                        raise RuntimeError('SNMP routing-neighbor helper returned no complete rows')
                    successful_variants.add(variant)
                    variant_records.extend(records)
                except Exception as exc:
                    failed_variants.append(variant)
                    logger.info(
                        "SNMP %s neighbor collection for %s failed (%s); trying remaining source",
                        variant,
                        dev.get('hostname') or dev_id,
                        type(exc).__name__,
                    )

            if failed_variants:
                cli_categories.append(protocol)
            elif successful_variants == set(protocol_variants):
                # A verified empty MIB table is a successful current snapshot;
                # do not open SSH just to confirm it.
                successful_protocols.add(protocol)
                successful_snmp_protocols.add(protocol)

            protocol_neighbors: list[dict] = []
            for record in variant_records:
                if not isinstance(record, dict):
                    continue
                if protocol == 'bgp':
                    neighbor_ip = str(record.get('neighbor_ip') or record.get('peer_ip') or '').strip()
                    if not neighbor_ip:
                        continue
                    neighbor_id = str(record.get('router_id') or neighbor_ip).strip()
                    try:
                        remote_as = int(record.get('remote_as') or 0)
                    except (TypeError, ValueError, OverflowError):
                        remote_as = 0
                    try:
                        local_as = int(record.get('local_as') or 0)
                    except (TypeError, ValueError, OverflowError):
                        local_as = 0
                    uptime_seconds = record.get('uptime_seconds')
                    protocol_neighbors.append({
                        'device_id': dev_id,
                        'protocol': 'bgp',
                        'peer_key': record.get('peer_key') or neighbor_ip,
                        'neighbor_id': neighbor_id,
                        'neighbor_ip': neighbor_ip,
                        'state': str(record.get('state') or ''),
                        'uptime': str(uptime_seconds) if uptime_seconds is not None else '',
                        'local_as': local_as,
                        'remote_as': remote_as,
                        'area_id': '',
                        'local_interface': str(record.get('interface') or ''),
                    })
                else:
                    neighbor_ip = str(record.get('neighbor_ip') or record.get('peer_ip') or '').strip()
                    if protocol == 'isis':
                        neighbor_id = str(
                            record.get('neighbor_system_id')
                            or record.get('neighbor_id')
                            or record.get('system_id')
                            or ''
                        ).strip()
                    else:
                        neighbor_id = str(
                            record.get('router_id')
                            or record.get('neighbor_id')
                            or neighbor_ip
                        ).strip()
                    if not neighbor_id and not neighbor_ip:
                        continue
                    try:
                        local_as = int(record.get('local_as') or 0)
                    except (TypeError, ValueError, OverflowError):
                        local_as = 0
                    try:
                        remote_as = int(record.get('remote_as') or 0)
                    except (TypeError, ValueError, OverflowError):
                        remote_as = 0
                    protocol_neighbors.append({
                        'device_id': dev_id,
                        'protocol': protocol,
                        'neighbor_id': neighbor_id or neighbor_ip,
                        'neighbor_ip': neighbor_ip or (neighbor_id if protocol != 'isis' else ''),
                        'state': str(record.get('state') or ''),
                        'uptime': '',
                        'local_as': local_as,
                        'remote_as': remote_as,
                        'area_id': str(record.get('area_id') or ('0.0.0.0' if protocol == 'ospf' else '')),
                        'local_interface': str(record.get('interface') or ''),
                    })

            complete_empty_snapshot = (
                not variant_records
                and not failed_variants
                and successful_variants == set(protocol_variants)
            )
            if failed_variants:
                # The CLI category represents the complete protocol snapshot;
                # do not mix rows from only one successful SNMP MIB variant
                # with that fallback result.
                successful_protocols.discard(protocol)
                successful_snmp_protocols.discard(protocol)
                continue
            if len(protocol_neighbors) != len(variant_records):
                successful_protocols.discard(protocol)
                successful_snmp_protocols.discard(protocol)
                if protocol not in cli_categories:
                    cli_categories.append(protocol)
                logger.info(
                    "SNMP %s neighbor snapshot for %s contained rows that could not be normalized; trying CLI fallback",
                    protocol,
                    dev.get('hostname') or dev_id,
                )
                continue
            if not protocol_neighbors and not complete_empty_snapshot:
                successful_protocols.discard(protocol)
                successful_snmp_protocols.discard(protocol)
                if protocol not in cli_categories:
                    cli_categories.append(protocol)
                continue
            neighbors.extend(protocol_neighbors)

        if cli_categories:
            ip = dev.get('ip_address')
            port = int(dev.get('management_port') or dev.get('port') or 22)
            from drivers.ssh_compat import is_ssh_port_open
            if not is_ssh_port_open(ip, port):
                logger.warning(
                    "CLI fallback for routing protocols on %s skipped: SSH port %s is closed/unreachable",
                    dev.get('hostname') or dev_id,
                    port,
                )
            else:
                cli_overrides = policy_override_categories.get(dev_id, set()) & set(cli_categories)
                try:
                    payload = collect_operational_data(
                        dev,
                        categories=cli_categories,
                        policy_override_categories=cli_overrides or None,
                    )
                except Exception as exc:
                    logger.debug(
                        "CLI routing-neighbor fallback failed for %s (%s)",
                        dev.get('hostname') or dev_id,
                        type(exc).__name__,
                    )
                    payload = {}

                for cat_res in payload.get('categories', []):
                    key = str(cat_res.get('key') or '').strip().lower()
                    if key not in cli_categories or key not in {'bgp', 'ospf', 'eigrp', 'isis', 'rip'}:
                        continue
                    parse_status = str(cat_res.get('parse_status') or '').strip().lower()
                    records = cat_res.get('records') or []
                    cli_neighbors: list[dict] = []
                    if key == 'bgp':
                        for record in records:
                            neighbor_ip = _routing_record_value(
                                record, 'bgp_neigh', 'bgp_neighbor', 'neighbor',
                                'peer_address', 'peer', 'neighbor_ip', 'peer_ip',
                            )
                            if not neighbor_ip:
                                continue

                            remote_as = 0
                            for field in ('neigh_as', 'asn', 'as', 'peer_as', 'remote_as', 'neighbor_as'):
                                value = _routing_record_value(record, field)
                                if value not in (None, ''):
                                    try:
                                        remote_as = int(value)
                                        break
                                    except (TypeError, ValueError, OverflowError):
                                        continue

                            local_as = 0
                            for field in ('local_as', 'local_as_num', 'local_as_number', 'my_as'):
                                value = _routing_record_value(record, field)
                                if value not in (None, ''):
                                    try:
                                        local_as = int(value)
                                        break
                                    except (TypeError, ValueError, OverflowError):
                                        continue

                            state_raw = _routing_record_value(
                                record, 'state_pfxrcd', 'state', 'pfx_rcd', 'status'
                            )
                            state = 'Established'
                            if state_raw:
                                if str(state_raw).isdigit():
                                    state = 'Established'
                                elif str(state_raw).lower() in ('established', 'established/established'):
                                    state = 'Established'
                                else:
                                    state = str(state_raw)

                            uptime = _routing_record_value(
                                record, 'up_down', 'uptime', 'elapsed_time', 'time'
                            )
                            cli_neighbors.append({
                                'device_id': dev_id,
                                'protocol': 'bgp',
                                'neighbor_id': str(neighbor_ip),
                                'neighbor_ip': str(neighbor_ip),
                                'state': state,
                                'uptime': str(uptime),
                                'local_as': local_as,
                                'remote_as': remote_as,
                                'area_id': '',
                                'local_interface': '',
                            })
                    else:
                        for record in records:
                            neighbor_id = _routing_record_value(
                                record, 'neighbor_id', 'router_id', 'system_id', 'peer', 'neighbor'
                            )
                            neighbor_ip = _routing_record_value(
                                record, 'address', 'ip_address', 'neighbor_address',
                                'neighbor_ip', 'peer_ip', 'peer_address', 'next_hop'
                            )
                            if not neighbor_id and not neighbor_ip:
                                continue

                            state = _routing_record_value(record, 'state', 'status')
                            local_interface = _routing_record_value(
                                record, 'interface', 'interface_name', 'local_interface', 'ifname'
                            )
                            area_id = _routing_record_value(record, 'area_id') or ('0.0.0.0' if key == 'ospf' else '')
                            cli_neighbors.append({
                                'device_id': dev_id,
                                'protocol': key,
                                'neighbor_id': neighbor_id or neighbor_ip,
                                'neighbor_ip': neighbor_ip or neighbor_id,
                                'state': state,
                                'uptime': '',
                                'local_as': 0,
                                'remote_as': 0,
                                'area_id': area_id,
                                'local_interface': local_interface,
                            })

                    if (
                        cat_res.get('success')
                        and parse_status == 'matched'
                        and records
                        and len(cli_neighbors) == len(records)
                    ):
                        successful_protocols.add(key)
                        neighbors.extend(cli_neighbors)
                    else:
                        successful_protocols.discard(key)
                        logger.info(
                            "CLI %s neighbor snapshot for %s was empty or incomplete; preserving the last good snapshot",
                            key,
                            dev.get('hostname') or dev_id,
                        )

        return {
            'device_id': dev_id,
            'success': bool(successful_protocols),
            'protocols': sorted(successful_protocols),
            'snmp_protocols': sorted(successful_snmp_protocols),
            'neighbors': neighbors,
        }

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(collect_neighbors, dev): dev for dev in l3_devices}
        for future in as_completed(future_map):
            try:
                collection_results.append(future.result())
            except Exception as e:
                logger.debug(f"[Scheduler Job] ThreadPool error during neighbor collection: {e}")
                device = future_map[future]
                collection_results.append({
                    'device_id': str(device.get('id') or ''),
                    'success': False,
                    'protocols': [],
                    'snmp_protocols': [],
                    'neighbors': [],
                })

    successful_protocols = sorted({
        str(protocol).strip().lower()
        for result in collection_results
        for protocol in (result.get('protocols') or [])
        if str(protocol).strip()
    })
    db_conn = get_db_connection()
    summary: dict[str, Any] = {"updated_devices": 0, "updated_protocols": 0, "inserted_neighbors": 0}
    try:
        last_update = _beijing_now_iso()
        summary = _persist_routing_neighbor_results(db_conn, collection_results, last_update)
        if summary['updated_protocols']:
            logger.info(
                "Successfully synced %s routing neighbors to DB across %s device(s) and %s protocol(s).",
                summary['inserted_neighbors'],
                summary['updated_devices'],
                summary['updated_protocols'],
            )
        else:
            logger.warning(
                "No routing-neighbor protocol collection succeeded; preserving existing routing facts."
            )
        # Keep the topology evidence graph in sync with the routing inventory.
        # Routing collection is scheduled independently from LLDP discovery,
        # so waiting for the next topology run leaves the L3 view stale.
        try:
            from services.topology_service import _sync_evidence_graph_from_observations
            _sync_evidence_graph_from_observations()
        except Exception:
            logger.debug("Failed to project routing neighbors into topology graph", exc_info=True)
    except Exception as db_err:
        logger.error("Failed to write routing neighbors to DB: %s", db_err)
    finally:
        db_conn.close()

    if set(successful_protocols) & {'bgp', 'ospf'}:
        devices_by_id = {str(device.get('id') or ''): device for device in l3_devices}
        from services.background_monitor_service import _collect_protocol_neighbor_alerts

        for result in collection_results:
            device_id = str(result.get('device_id') or '')
            device = devices_by_id.get(device_id)
            if not device or not result.get('success'):
                continue
            protocol_rows: dict[str, list[dict[str, Any]]] = {}
            snmp_protocols_for_alerts = {
                str(protocol or '').strip().lower()
                for protocol in (result.get('snmp_protocols') or [])
            }
            alert_protocols = snmp_protocols_for_alerts & {'bgp'}
            if 'ospf' in (result.get('protocols') or []):
                alert_protocols.add('ospf')
            for protocol in alert_protocols:
                normalized_protocol = str(protocol or '').strip().lower()
                if normalized_protocol in {'bgp', 'ospf'}:
                    protocol_rows[normalized_protocol] = []
            for row in result.get('neighbors') or []:
                protocol = str(row.get('protocol') or '').strip().lower()
                if protocol in alert_protocols:
                    protocol_rows.setdefault(protocol, []).append(row)
            if protocol_rows:
                try:
                    asyncio.run(_collect_protocol_neighbor_alerts(
                        device,
                        str(device.get('ip_address') or ''),
                        collected_snapshots=protocol_rows,
                    ))
                except Exception as alert_exc:
                    logger.warning(
                        "Protocol alert projection failed for scheduled snapshot %s (%s)",
                        device_id,
                        type(alert_exc).__name__,
                    )

    logger.info("[Scheduler Job] sync_routing_neighbors_job completed.")
    successful_devices = sum(1 for result in collection_results if result.get('success'))
    return {
        **summary,
        "target_count": len(l3_devices),
        "updated_devices": int(summary.get('updated_devices') or 0),
        "failed_devices": max(0, len(l3_devices) - successful_devices),
        "collected_protocols": successful_protocols,
    }


def sync_bgp_routes_job(device_ids: set[str] | None = None):
    """System periodic task: Collect BGP routing tables from L3 devices.

    Collects both the global/default BGP table AND per-VRF BGP tables.
    VRF names are sourced from the CMDB ``vrfs`` table.
    """
    logger.info("[Scheduler Job] Starting sync_bgp_routes_job...")
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM devices WHERE status = 'online'").fetchall()
        devices = [dict(row) for row in rows]

        bgp_route_rows = conn.execute(
            "SELECT DISTINCT device_id FROM route_table WHERE LOWER(COALESCE(protocol, '')) IN ('b', 'bgp')"
        ).fetchall()
        bgp_route_device_ids = {str(row['device_id']) for row in bgp_route_rows if row['device_id']}

        # Scope each VRF to its actual device. The old global VRF list sent
        # every configured VRF to every BGP device, opening needless SSH
        # sessions and producing false failures on unrelated devices.
        vrf_rows = conn.execute(
            """
            SELECT i.device_id, v.vrf_name
            FROM interfaces i
            JOIN vrfs v ON v.id = i.vrf_id
            WHERE COALESCE(v.vrf_name, '') <> ''
            UNION
            SELECT device_id, vrf_name FROM route_table
            WHERE COALESCE(vrf_name, '') <> ''
            UNION
            SELECT device_id, vrf_name FROM bgp_route_table
            WHERE COALESCE(vrf_name, '') <> ''
            ORDER BY device_id, vrf_name
            """
        ).fetchall()
        vrfs_by_device: dict[str, set[str]] = {}
        for row in vrf_rows:
            device_id = str(row['device_id'] or '')
            vrf_name = str(row['vrf_name'] or '').strip()
            if device_id and vrf_name and vrf_name.casefold() != 'default':
                vrfs_by_device.setdefault(device_id, set()).add(vrf_name)
    finally:
        conn.close()

    if device_ids is not None:
        devices = [device for device in devices if str(device.get('id') or '') in device_ids]

    if not devices:
        logger.info("[Scheduler Job] No online devices found for BGP routes sync.")
        return

    _L3_ROLES = {'router', 'gateway', 'core', 'dist', 'distribution', 'aggregation', 'l3switch', 'firewall', 'load-balancer'}
    l3_devices = []
    auto_bgp_devices: set[str] = set()
    for device in devices:
        if (
            normalize_device_role(device.get('role')) not in _L3_ROLES
            and not should_collect(device, 'routes')
            and not should_collect(device, 'bgp')
        ):
            continue
        explicit_bgp = explicit_collector_override(device, 'bgp')
        auto_bgp = (
            should_collect(device, 'routes')
            and
            not should_collect(device, 'bgp')
            and explicit_bgp is not False
            and str(device.get('id')) in bgp_route_device_ids
        )
        if should_collect(device, 'bgp') or auto_bgp:
            l3_devices.append(device)
            if auto_bgp:
                auto_bgp_devices.add(device.get('hostname') or device.get('ip_address') or str(device.get('id')))

    if not l3_devices:
        logger.info("[Scheduler Job] No eligible L3 routing devices found.")
        return

    scoped_vrfs = sorted({vrf for values in vrfs_by_device.values() for vrf in values})
    logger.info(f"[Scheduler Job] BGP sync: {len(l3_devices)} devices, "
                f"device-scoped VRFs: {scoped_vrfs or ['(none)']}")
    if auto_bgp_devices:
        logger.info(
            "[Scheduler Job] Auto-enabled BGP route collection from route evidence for: %s",
            ', '.join(sorted(auto_bgp_devices)),
        )

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from services.operational_data_service import (
        collect_operational_data,
        _build_connection_params,
        _parse_bgp_routes_raw,
        PLATFORM_DEVICE_TYPE_MAP,
    )
    from netmiko import ConnectHandler
    from drivers.ssh_compat import build_netmiko_compatibility_kwargs

    workers = min(5, len(l3_devices))
    all_routes = []
    successful_device_vrfs: set[tuple[str, str]] = set()
    failed_device_vrfs: set[tuple[str, str]] = set()

    # ── Platform → VRF BGP command mapping ─────────────────
    VRF_BGP_CMD = {
        'cisco_ios': 'show ip bgp vrf {vrf}',
        'cisco_nxos': 'show bgp vrf {vrf} ipv4 unicast',
        'arista_eos': 'show ip bgp vrf {vrf}',
        'huawei_vrp': 'display bgp vpnv4 vpn-instance {vrf} routing-table',
        'h3c_comware': 'display bgp vpnv4 vpn-instance {vrf} routing-table',
        'ruijie_rgos': 'show ip bgp vrf {vrf}',
    }

    def _normalize_records(records: list[dict], device_id: str, vrf_name: str, local_as: int = 0) -> list[dict]:
        """Normalize a set of parsed BGP records into our DB schema."""
        res = []
        for r in records:
            prefix = _routing_record_value(r, 'prefix', 'network')
            next_hop = _routing_record_value(r, 'next_hop', 'nexthop')
            if not prefix or not next_hop:
                continue

            raw_lp = _routing_record_value(r, 'loc_pref', 'local_pref', 'local_preference') or 0
            try:
                loc_pref = int(raw_lp) if raw_lp != '' else 0
            except (ValueError, TypeError):
                loc_pref = 0

            raw_metric = _routing_record_value(r, 'metric') or 0
            try:
                metric = int(raw_metric) if raw_metric != '' else 0
            except (ValueError, TypeError):
                metric = 0

            raw_weight = _routing_record_value(r, 'weight') or 0
            try:
                weight = int(raw_weight) if raw_weight != '' else 0
            except (ValueError, TypeError):
                weight = 0

            as_path = _routing_record_value(r, 'as_path', 'path', 'attributes')
            origin = _routing_record_value(r, 'origin')
            if origin and origin not in as_path:
                as_path = f"{as_path} {origin}".strip() if as_path else origin

            is_best = _routing_record_value(r, 'is_best', 'best') or 0
            if not is_best:
                flags_val = str(_routing_record_value(r, 'path_selection', 'flags', 'status') or '')
                if '>' in flags_val:
                    is_best = 1

            res.append({
                'device_id': device_id,
                'vrf_name': vrf_name,
                'prefix': prefix,
                'next_hop': next_hop,
                'metric': metric,
                'loc_pref': loc_pref,
                'weight': weight,
                'as_path': as_path,
                'local_as': local_as,
                'is_best': is_best,
                'is_active': _routing_record_value(r, 'is_active', 'active') or is_best,
            })
        return res

    def collect_bgp_routes(dev: dict) -> tuple[list[dict], set[str], set[str]]:
        dev_id = dev['id']
        from core.platform_utils import normalize_device_platform
        platform = normalize_device_platform(dev.get('vendor'), dev.get('platform'))
        res = []
        successful_vrfs: set[str] = set()
        failed_vrfs: set[str] = set()
        local_as = 0

        # ── 1. Collect default/global BGP table and BGP summary via standard flow ──
        # Keep the full BGP RIB on the existing platform CLI/TextFSM path for
        # now. The integrated SNMP neighbor collector describes sessions, and
        # IP-FORWARD-MIB describes selected forwarding routes; neither is an
        # equivalent snapshot for this table's per-path AS path, local
        # preference, weight, and best-path fields. Projecting either as a
        # complete BGP RIB would silently change this fact table's meaning.
        try:
            auto_bgp = str(dev.get('id')) in bgp_route_device_ids and not should_collect(dev, 'bgp')
            payload = collect_operational_data(
                dev,
                categories=['bgp', 'bgp_routes'],
                policy_override_categories={'bgp', 'bgp_routes'} if auto_bgp else None,
            )
            bgp_records = []
            bgp_routes_records = []
            bgp_routes_result = None
            for cat_res in payload.get('categories', []):
                if cat_res.get('key') == 'bgp':
                    bgp_records = cat_res.get('records', [])
                elif cat_res.get('key') == 'bgp_routes':
                    bgp_routes_result = cat_res
                    bgp_routes_records = cat_res.get('records', [])

            if bgp_records:
                local_as = _routing_record_value(
                    bgp_records[0], 'local_as', 'local_as_number', 'local_as_num'
                ) or 0

            normalized_bgp_routes = _normalize_records(
                bgp_routes_records, dev_id, 'default', local_as
            )
            parse_status = str((bgp_routes_result or {}).get('parse_status') or '').strip().lower()
            if (
                bgp_routes_result
                and bgp_routes_result.get('success')
                and parse_status == 'matched'
                and bgp_routes_records
                and len(normalized_bgp_routes) == len(bgp_routes_records)
            ):
                res.extend(normalized_bgp_routes)
                successful_vrfs.add('default')
            else:
                failed_vrfs.add('default')
        except Exception as e:
            failed_vrfs.add('default')
            logger.debug(f"[Scheduler Job] Default BGP collection failed for "
                         f"{dev.get('hostname')}: {e}")

        # ── 2. Collect per-VRF BGP tables ──────────────────────────
        device_vrfs = sorted(vrfs_by_device.get(str(dev_id), set()))
        if device_vrfs:
            if dev.get('platform_profile_id'):
                from services.platform_registry_service import execute_platform_action
                registry_user = {
                    'id': f"scheduler:{dev_id}",
                    'username': 'scheduler-collector',
                    'role': 'Operator',
                    'tenant_id': dev.get('tenant_id') or '',
                }
                for vrf_name in device_vrfs:
                    try:
                        result = execute_platform_action(
                            str(dev_id),
                            'get_bgp_routes_vrf',
                            user=registry_user,
                            parameters={'vrf': vrf_name},
                        )
                        records = result.get('records') or []
                        normalized_records = _normalize_records(records, dev_id, vrf_name, local_as)
                        if (
                            result.get('success')
                            and str(result.get('parse_status') or '').strip().lower() == 'matched'
                            and records
                            and len(normalized_records) == len(records)
                        ):
                            res.extend(normalized_records)
                            successful_vrfs.add(vrf_name)
                        else:
                            failed_vrfs.add(vrf_name)
                    except Exception as exc:
                        failed_vrfs.add(vrf_name)
                        logger.debug(
                            "[Scheduler Job] Registry BGP VRF collection failed for %s/%s: %s",
                            dev.get('hostname'), vrf_name, exc,
                        )
                return res, successful_vrfs, failed_vrfs
            vrf_cmd_template = VRF_BGP_CMD.get(platform, VRF_BGP_CMD['cisco_ios'])
            try:
                conn_params = _build_connection_params(dev)
                with limited_connect_handler(dev, ConnectHandler, **conn_params) as client:
                    if conn_params.get('secret'):
                        try:
                            client.enable()
                        except Exception:
                            pass

                    for vrf_name in device_vrfs:
                        try:
                            cmd = vrf_cmd_template.format(vrf=vrf_name)
                            output = client.send_command(
                                cmd,
                                cmd_verify=False,
                                strip_prompt=True,
                                strip_command=True,
                                read_timeout=30,
                            )
                            if not output or not output.strip():
                                failed_vrfs.add(vrf_name)
                                continue
                            # Skip error responses
                            lowered = output.strip().lower()
                            if any(err in lowered for err in (
                                '% invalid', 'not exist', 'not found',
                                'no matching', 'address family not',
                             )):
                                failed_vrfs.add(vrf_name)
                                continue

                            records = _parse_bgp_routes_raw(output, platform)
                            normalized_records = _normalize_records(records, dev_id, vrf_name, local_as)
                            if not records or len(normalized_records) != len(records):
                                failed_vrfs.add(vrf_name)
                                continue
                            res.extend(normalized_records)
                            successful_vrfs.add(vrf_name)
                            failed_vrfs.discard(vrf_name)
                            if normalized_records:
                                logger.debug(
                                    f"[Scheduler Job] {dev.get('hostname')}: "
                                    f"VRF {vrf_name} → {len(normalized_records)} BGP routes"
                                )
                        except Exception as vrf_err:
                            failed_vrfs.add(vrf_name)
                            logger.debug(
                                f"[Scheduler Job] VRF {vrf_name} BGP failed on "
                                f"{dev.get('hostname')}: {vrf_err}"
                            )
            except Exception as conn_err:
                failed_vrfs.update(device_vrfs)
                logger.debug(
                    f"[Scheduler Job] VRF SSH connection failed for "
                    f"{dev.get('hostname')}: {conn_err}"
                )

        return res, successful_vrfs, failed_vrfs

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(collect_bgp_routes, dev): dev for dev in l3_devices}
        for future in as_completed(future_map):
            dev = future_map[future]
            dev_id = str(dev.get('id') or '')
            try:
                res, successful_vrfs, failed_vrfs = future.result()
                all_routes.extend(res)
                successful_device_vrfs.update((dev_id, vrf) for vrf in successful_vrfs if dev_id)
                failed_device_vrfs.update((dev_id, vrf) for vrf in failed_vrfs if dev_id)
            except Exception as e:
                if dev_id:
                    failed_device_vrfs.add((dev_id, 'unknown'))
                logger.debug(f"[Scheduler Job] ThreadPool error during BGP routes collection: {e}")

    # Multiple valid paths can share prefix/next-hop/AS path. Preserve paths
    # whose best/active state differs, but avoid duplicate records returned by
    # overlapping global/VRF collection paths.
    unique_routes: dict[tuple[str, ...], dict] = {}
    for item in all_routes:
        unique_routes.setdefault(_bgp_route_identity(item), item)
    all_routes = list(unique_routes.values())

    db_conn = get_db_connection()
    try:
        # Replace only protocol tables confirmed complete for their own
        # device/VRF. A failed device or VRF keeps its last good snapshot,
        # including during an unscoped refresh.
        for device_id, vrf_name in sorted(successful_device_vrfs):
            db_conn.execute(
                "DELETE FROM bgp_route_table WHERE device_id = ? AND COALESCE(vrf_name, 'default') = ?",
                (device_id, vrf_name),
            )
        last_update = _beijing_now_iso()
        for item in all_routes:
            if (str(item.get('device_id') or ''), str(item.get('vrf_name') or 'default')) not in successful_device_vrfs:
                continue
            uid = '_'.join(_bgp_route_identity(item))
            db_conn.execute('''
                INSERT INTO bgp_route_table (
                    id, device_id, vrf_name, prefix, next_hop, metric, loc_pref, weight, as_path, local_as, is_best, is_active, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    metric = excluded.metric,
                    loc_pref = excluded.loc_pref,
                    weight = excluded.weight,
                    as_path = excluded.as_path,
                    local_as = excluded.local_as,
                    is_best = excluded.is_best,
                    is_active = excluded.is_active,
                    last_updated = excluded.last_updated
            ''', (
                uid,
                item['device_id'],
                item['vrf_name'],
                item['prefix'],
                item['next_hop'],
                item['metric'],
                item['loc_pref'],
                item['weight'],
                item['as_path'],
                item['local_as'],
                item['is_best'],
                item['is_active'],
                last_update
            ))
        db_conn.commit()

        # Count by VRF for informative logging
        vrf_counts = {}
        for item in all_routes:
            if (str(item.get('device_id') or ''), str(item.get('vrf_name') or 'default')) not in successful_device_vrfs:
                continue
            vrf_counts[item['vrf_name']] = vrf_counts.get(item['vrf_name'], 0) + 1
        vrf_summary = ', '.join(f"{k}={v}" for k, v in sorted(vrf_counts.items()))
        logger.info(
            "Synced %s BGP routes across %s successful device/VRF tables; preserved previous facts for %s failed tables. VRF breakdown: %s",
            sum(vrf_counts.values()), len(successful_device_vrfs), len(failed_device_vrfs), vrf_summary or 'none',
        )
    except Exception as db_err:
        logger.error("Failed to write BGP routes to DB: %s", db_err)
    finally:
        db_conn.close()

    logger.info("[Scheduler Job] sync_bgp_routes_job completed.")

