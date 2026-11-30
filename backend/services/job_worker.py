"""Worker abstraction for unified jobs.

Database target claiming supplies cross-process/device locking. The local
executor only controls work within this API/worker process.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from fastapi import HTTPException

from core.tenant_policy import TENANT_ISOLATION_ENABLED
from database import get_db_connection
from services.discovery_service import DiscoveryService
from services.job_service import claim_targets, complete_target, get_job, redact_sensitive_text


logger = logging.getLogger(__name__)


def _authorize_interface_collection_target(job: dict, scope: dict, target: dict) -> None:
    """Re-verify initiator status, role, and target device scope before execution (C-05).

    Runs immediately prior to invoking any collector so that permissions
    revoked, accounts deactivated, or devices moved out of scope after job
    enqueue time cannot trigger collection.
    """
    from services.rack_scope_service import allowed_resource_scope, enforce_loaded_resource

    has_initiated_id = 'initiated_by_user_id' in scope
    initiated_by_user_id = str(scope.get('initiated_by_user_id') or '').strip()
    created_by = str(job.get('created_by') or '').strip()
    device_id = str(target.get('target_id') or '').strip()
    if not device_id:
        raise PermissionError("Collection target device_id is missing")

    conn = get_db_connection()
    try:
        if has_initiated_id:
            if not initiated_by_user_id:
                raise PermissionError("Collection initiator identity is missing")
            user_row = conn.execute(
                """SELECT id, username, role, status, tenant_id, role_profile, scope_mode
                     FROM users
                    WHERE id = ?
                    LIMIT 1""",
                (initiated_by_user_id,),
            ).fetchone()
        else:
            if not created_by:
                raise PermissionError("Collection initiator identity is missing")
            user_row = conn.execute(
                """SELECT id, username, role, status, tenant_id, role_profile, scope_mode
                     FROM users
                    WHERE username = ?
                    LIMIT 1""",
                (created_by,),
            ).fetchone()

        if not user_row:
            raise PermissionError("Collection initiator account no longer exists")

        user_dict = dict(user_row)
        if str(user_dict.get('status') or '').strip().lower() != 'active':
            raise PermissionError("Collection initiator account is inactive")

        current_user = {
            'id': user_dict['id'],
            'user_id': user_dict['id'],
            'username': user_dict.get('username') or '',
            'role': user_dict.get('role') or '',
            'tenant_id': user_dict.get('tenant_id') or '',
            'role_profile': user_dict.get('role_profile') or '',
            'scope_mode': user_dict.get('scope_mode') or 'legacy',
        }

        current_scope = allowed_resource_scope(conn, current_user, 'asset', 'update')
        if current_scope.site_ids == () and not current_scope.device_group_ids:
            raise PermissionError("Collection initiator no longer holds asset update permission")

        device_row = conn.execute(
            """SELECT d.id AS device_id, d.asset_id, d.device_group_id,
                      COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id,
                      COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id
                 FROM devices d
                 LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                 LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
                WHERE d.id = ?
                LIMIT 1""",
            (device_id,),
        ).fetchone()
        if not device_row:
            raise RuntimeError(f"Target device not found: {device_id}")

        device_record = dict(device_row)
        try:
            enforce_loaded_resource(current_user, device_record, 'asset', 'update')
        except HTTPException as exc:
            raise PermissionError("Insufficient permission for target device at execution time") from exc

        auth_scope = scope.get('auth_scope')
        if isinstance(auth_scope, dict):
            queued_tenant = auth_scope.get('tenant_id')
            if TENANT_ISOLATION_ENABLED and queued_tenant and device_record.get('site_tenant_id') != queued_tenant:
                raise PermissionError("Target device tenant changed outside queued job scope")
            queued_sites = auth_scope.get('site_ids')
            queued_groups = auth_scope.get('device_group_ids')
            if queued_sites is not None or queued_groups is not None:
                in_queued_site = queued_sites is not None and device_record.get('site_id') in set(queued_sites)
                in_queued_group = (
                    queued_groups is not None
                    and bool(device_record.get('device_group_id'))
                    and device_record.get('device_group_id') in set(queued_groups)
                )
                if not (in_queued_site or in_queued_group):
                    raise PermissionError("Target device moved outside queued job scope")
    finally:
        conn.close()


def _execute_target(job: dict, target: dict) -> dict:
    job_type = job.get('job_type') or 'generic'
    if job_type == 'credential_password_sync':
        from services.credential_password_sync_service import execute_credential_sync_target
        return execute_credential_sync_target(target['id'])
    if job_type == 'discovery':
        result = DiscoveryService().discover_device(
            target['target_id'], requested_by=job.get('created_by') or 'system',
        )
        if not result.get('success'):
            raise RuntimeError(result.get('error') or 'Discovery failed')
        return result
    if job_type == 'interface_collection':
        try:
            scope = json.loads(job.get('scope_json') or '{}')
        except (TypeError, ValueError):
            scope = {}
        if not isinstance(scope, dict):
            scope = {}
        if (
            'initiated_by_user_id' in scope
            or 'auth_scope' in scope
            or bool(job.get('id'))
            or bool(job.get('created_by'))
        ):
            _authorize_interface_collection_target(job, scope, target)
        if scope.get('cmdb_cli_only') is True:
            from services.cmdb_cli_collection_service import collect_cmdb_interface_status_target

            return collect_cmdb_interface_status_target(target['target_id'])
        from services.interface_collection_service import collect_interface_status_target

        return collect_interface_status_target(
            target['target_id'],
            require_online_network_device=True,
        )
    raise RuntimeError(f"No worker handler registered for job_type '{job_type}'")


def run_job(job_id: str) -> dict:
    """Run queued targets until exhausted or cancellation is requested."""
    while True:
        job = get_job(job_id)
        if job.get('cancel_requested') or job.get('status') in {'succeeded', 'partially_failed', 'failed', 'cancelled', 'timeout'}:
            return job
        targets = claim_targets(job_id)
        if not targets:
            return get_job(job_id)
        workers = min(max(1, int(job.get('concurrency_limit') or 1)), len(targets))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f'nexora-job-{job_id[:8]}') as executor:
            futures = {executor.submit(_execute_target, job, target): target for target in targets}
            for future in as_completed(futures):
                target = futures[future]
                try:
                    result = future.result(timeout=max(1, int(job.get('timeout_seconds') or 300)))
                    if result.get('success') is False:
                        raise RuntimeError(result.get('message') or 'Job target failed')
                    complete_target(target['id'], status='succeeded', result=result)
                except Exception as exc:
                    logger.error("Job %s target %s failed: %s", job_id, target['target_id'], exc, exc_info=True)
                    complete_target(
                        target['id'],
                        status='failed',
                        error_message=redact_sensitive_text(str(exc)),
                    )
