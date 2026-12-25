from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field
from core.rbac import require_permission
from database import get_db_connection
from services import job_service
from services.job_worker import run_job
router = APIRouter()
_JOB_COLS = (
    "id, device_id, task_name, status, output, created_at, job_type, created_by, "
    "started_at, finished_at, updated_at, progress, total_targets, success_count, "
    "failed_count, cancel_requested, error_summary, concurrency_limit, retry_limit, "
    "timeout_seconds, scope_json"
)
_TIME_RANGE_DAYS = {"24h": 1, "7d": 7, "30d": 30}

def _job_list_scope_filter(conn, user: dict) -> tuple[str, list[object]]:
    """Keep CMDB interface jobs out of the generic list when any target is hidden."""
    from core.rbac import is_global_administrator
    if is_global_administrator(user):
        return "", []
    from services import cmdb_service
    from services.rack_scope_service import allowed_resource_scope
    scope = allowed_resource_scope(conn, user, "asset", "view")
    if scope.site_ids == () and not scope.device_group_ids:
        return "jobs.job_type <> ?", ["interface_collection"]
    site_expr = "COALESCE(NULLIF(scope_pa.site_id, ''), NULLIF(scope_d.site_id, ''), NULLIF(scope_jt.site_id, ''))"
    target_clauses, target_params = cmdb_service._build_device_asset_scope_sql(
        tenant_id=scope.tenant_id, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids,
        site_expr=site_expr, device_alias="scope_d", site_alias="scope_s",
    )
    if not target_clauses:
        return "jobs.job_type <> ?", ["interface_collection"]
    visibility_sql = f"""(
        jobs.job_type <> ?
        OR (
            EXISTS (SELECT 1 FROM job_targets visible_target WHERE visible_target.job_id = jobs.id)
            AND NOT EXISTS (
                SELECT 1 FROM job_targets scope_jt
                LEFT JOIN devices scope_d ON scope_jt.target_type = 'device' AND scope_d.id = scope_jt.target_id
                LEFT JOIN physical_assets scope_pa ON scope_pa.id = scope_d.asset_id
                LEFT JOIN sites scope_s ON scope_s.id = {site_expr}
                WHERE scope_jt.job_id = jobs.id AND NOT ({' AND '.join(target_clauses)})
            )
        )
    )"""
    return visibility_sql, ["interface_collection", *target_params]

def _call_job_op(fn, *args, error_status: int = 409, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=error_status, detail=str(exc)) from exc

class JobCreate(BaseModel):
    job_type: str
    task_name: str
    targets: list[dict]
    steps: list[str] = Field(default_factory=lambda: ["execute"])
    concurrency_limit: int = Field(5, ge=1, le=200)
    retry_limit: int = Field(0, ge=0, le=10)
    timeout_seconds: int = Field(300, ge=1, le=86400)
    scope: dict = Field(default_factory=dict)

class TargetComplete(BaseModel):
    status: str
    result: dict = Field(default_factory=dict)
    error_message: str = ""

@router.get("/jobs")
def read_jobs(
    status: Optional[str] = Query(default=None),
    time_range: Optional[str] = Query(default=None),
    page: Optional[int] = Query(default=None, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=200),
    _user=require_permission("job", "read"),
):
    conn = get_db_connection()
    try:
        where_clauses, params = [], []
        if status and status != "all":
            where_clauses.append("status = ?")
            params.append(status)
        if time_range and time_range in _TIME_RANGE_DAYS:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=_TIME_RANGE_DAYS[time_range])).isoformat()
            where_clauses.append("created_at >= ?")
            params.append(cutoff)
        scope_filter, scope_params = _job_list_scope_filter(conn, _user)
        if scope_filter:
            where_clauses.append(scope_filter)
            params.extend(scope_params)
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        if page is None or page_size is None:
            rows = conn.execute( f"SELECT {_JOB_COLS} FROM jobs {where_sql} ORDER BY created_at DESC LIMIT 500", tuple(params),).fetchall()
            return [job_service.sanitize_job_payload(dict(j)) for j in rows]
        total_row = conn.execute(f"SELECT COUNT(*) AS count FROM jobs {where_sql}", tuple(params)).fetchone()
        rows = conn.execute( f"SELECT {_JOB_COLS} FROM jobs {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",  (*params, page_size, (page - 1) * page_size),).fetchall()
        return { "items": [job_service.sanitize_job_payload(dict(j)) for j in rows],  "total": int(total_row["count"]) if total_row else 0,  "page": page, "page_size": page_size,}
    finally:
        conn.close()

@router.get("/jobs/{job_id}")
def read_job(job_id: str, _user=require_permission("job", "read")):
    conn = get_db_connection()
    try:
        job = _call_job_op(job_service.get_job, job_id, conn=conn, error_status=404)
        if job.get("job_type") == "interface_collection":
            from api.cmdb import _enforce_cmdb_interface_job_scope
            _enforce_cmdb_interface_job_scope(conn, _user, job)
        return job
    finally:
        conn.close()

@router.post("/jobs", status_code=201)
def create_job(body: JobCreate, user=require_permission("job", "execute")):
    return _call_job_op( job_service.create_job, **body.model_dump(), created_by=user.get("username", "system"), error_status=422,)

@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, user=require_permission("job", "execute")):
    return _call_job_op(job_service.request_cancel, job_id, requested_by=user.get("username", "system"))

@router.post("/jobs/{job_id}/claim-targets")
def claim_job_targets(job_id: str, limit: int | None = Query(None, ge=1, le=200), _user=require_permission("job", "execute")):
    return {"items": _call_job_op(job_service.claim_targets, job_id, limit=limit)}

@router.post("/jobs/targets/{target_id}/complete")
def complete_job_target(target_id: str, body: TargetComplete, _user=require_permission("job", "execute")):
    return _call_job_op(job_service.complete_target, target_id, **body.model_dump())

@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, user=require_permission("job", "execute")):
    return _call_job_op(job_service.retry_failed_targets, job_id, requested_by=user.get("username", "system"))

@router.post("/jobs/{job_id}/run")
def run_queued_job(job_id: str, background_tasks: BackgroundTasks, _user=require_permission("job", "execute")):
    job = _call_job_op(job_service.get_job, job_id, error_status=404)
    if job.get("job_type") == "credential_password_sync":
        from services.credential_password_sync_service import run_credential_password_sync_job
        background_tasks.add_task(run_credential_password_sync_job, job_id)
    else:
        background_tasks.add_task(run_job, job_id)
    return {"job_id": job_id, "status": "queued"}
