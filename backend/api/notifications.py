from datetime import datetime, timezone
from fastapi import APIRouter, Query, Body, HTTPException
from database import get_db_connection
from core.rbac import require_role
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate
router = APIRouter()

@router.get('/notifications')
def list_notifications( limit: int = Query(default=30, ge=1, le=200),  user_id: str | None = Query(default=None),  user=require_role('Viewer'),):
    """Build notification feed from recent jobs, playbooks, and scoped alerts."""
    actor_id = str(user.get('user_id') or user.get('id') or '')
    actor_username = str(user.get('username') or '').strip()
    is_admin = str(user.get('role') or '') == 'Administrator'
    if user_id and user_id != actor_id:
        raise HTTPException(status_code=403, detail='Cannot read another user notification state')
    user_id = actor_id
    conn = get_db_connection()
    try:
        scope = allowed_resource_scope(conn, user, 'asset', 'view')
        dev_pred, dev_params = device_scope_predicate(scope, device_alias='d')
        scope_clauses = [dev_pred] if dev_pred else []
        scope_values = list(dev_params)
        if scope.tenant_id:
            scope_clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
            scope_values.append(scope.tenant_id)
        scoped = bool(scope_clauses)
        notifications = []
        if is_admin and not scoped:
            jobs = conn.execute('SELECT id, task_name, status, created_at FROM jobs ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()
        elif actor_username:
            jobs = conn.execute(
                "SELECT id, task_name, status, created_at FROM jobs WHERE created_by = ? ORDER BY created_at DESC LIMIT ?",
                (actor_username, limit),
            ).fetchall()
        else:
            jobs = []
        for job in jobs:
            status = (job['status'] or '').lower()
            severity = 'high' if status == 'failed' else ('low' if status == 'success' else 'medium')
            title = 'Automation task failed' if status == 'failed' else ('Automation task completed' if status == 'success' else 'Automation task updated')
            notifications.append({
                'id': f"job-{job['id']}",
                'source': 'job',
                'title': title,
                'message': f"{job['task_name']} ({job['status']})",
                'severity': severity,
                'time': job['created_at'],
                'read': False,
            })
        if is_admin and not scoped:
            playbooks = conn.execute('SELECT id, scenario_name, status, created_at, dry_run FROM playbook_executions ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()
        elif actor_username:
            playbooks = conn.execute(
                "SELECT id, scenario_name, status, created_at, dry_run FROM playbook_executions WHERE created_by = ? ORDER BY created_at DESC LIMIT ?",
                (actor_username, limit),
            ).fetchall()
        else:
            playbooks = []
        for pb in playbooks:
            status = (pb['status'] or '').lower()
            severity = 'high' if status in ('failed', 'error') else ('low' if status in ('success', 'dry_run_complete') else 'medium')
            mode = 'dry-run' if int(pb['dry_run'] or 0) == 1 else 'execute'
            title = 'Playbook failed' if severity == 'high' else 'Playbook update'
            notifications.append({
                'id': f"playbook-{pb['id']}",
                'source': 'playbook',
                'title': title,
                'message': f"{pb['scenario_name']} [{mode}] ({pb['status']})",
                'severity': severity,
                'time': pb['created_at'],
                'read': False,
            })
        if scoped:
            alert_where = f"EXISTS (SELECT 1 FROM devices d WHERE d.id = a.device_id AND {' AND '.join(scope_clauses)})"
            alert_params = (*scope_values, limit)
        else:
            alert_where = "TRUE"
            alert_params = (limit,)
        alerts = conn.execute(
            f'''
            SELECT a.id, a.source, a.severity, a.title, a.message, a.created_at, a.resolved_at
            FROM alert_events a
            WHERE {alert_where}
            ORDER BY a.created_at DESC
            LIMIT ?
            ''',
            alert_params,
        ).fetchall()
        for alert in alerts:
            resolved = bool(alert['resolved_at'])
            notifications.append({
                'id': f"alert-{alert['id']}",
                'source': alert['source'] or 'alert',
                'title': alert['title'],
                'message': f"{alert['message']}{' (resolved)' if resolved else ''}",
                'severity': (alert['severity'] or 'medium').lower(),
                'time': alert['created_at'],
                'read': False,
            })
        notifications.sort(key=lambda x: x['time'] or '', reverse=True)
        merged = notifications[:limit]
        read_ids = set()
        if user_id and merged:
            merged_ids = [item['id'] for item in merged]
            rows = conn.execute(
                'SELECT notification_id FROM notification_reads WHERE user_id = ? AND notification_id = ANY(?)',
                (user_id, merged_ids),
            ).fetchall()
            read_ids = {r['notification_id'] for r in rows}
        for item in merged:
            item['read'] = item['id'] in read_ids
        return merged
    finally:
        conn.close()

@router.post('/notifications/read')
def mark_notifications_read(payload: dict = Body(...), user=require_role('Viewer')):
    user_id = str(user.get('user_id') or user.get('id') or '')
    if payload.get('user_id') and str(payload['user_id']) != user_id:
        raise HTTPException(status_code=403, detail='Cannot update another user notification state')
    notification_ids = payload.get('notification_ids') or []
    if not user_id:
        raise HTTPException(status_code=400, detail='user_id is required')
    if not isinstance(notification_ids, list) or not notification_ids:
        raise HTTPException(status_code=400, detail='notification_ids must be a non-empty array')
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn = get_db_connection()
    try:
        conn.executemany(
            '''
            INSERT INTO notification_reads (user_id, notification_id, read_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, notification_id) DO UPDATE SET read_at=excluded.read_at
            ''',
            [(user_id, str(nid), now) for nid in notification_ids]
        )
        conn.commit()
        return {'success': True, 'updated': len(notification_ids)}
    finally:
        conn.close()
