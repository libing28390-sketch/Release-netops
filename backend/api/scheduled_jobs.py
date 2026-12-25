from datetime import datetime, timedelta, timezone
import json
import logging
import re
from typing import Annotated, Optional
import uuid
from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel, Field
from core.rbac import authorize_resource, is_global_administrator, require_role
from core.read_cache import SCHEDULED_JOBS_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from core.scheduler_manager import refresh_dynamic_scheduler
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from services.audit_service import log_audit_event
from services.config_approval_service import consume_approval, verify_code
from services.scheduled_job_authorization import (
    assert_authorization_grant_link_access, authorize_job_resource, create_authorization_grant,
    current_authorization_grant_input, execution_snapshot, job_manifest_source_from_row,
    load_job_authorization_grant, manifest_hash, merge_job_source, normalize_authorization_grant,
    normalize_job_manifest, scheduled_job_approval_type, script_snapshot, validate_authorization_grant_ticket,
)
from services.scheduled_job_run_service import ( list_scheduled_job_runs, resolve_unknown_scheduled_job_run, serialize_scheduled_job_run,)
router = APIRouter()
logger = logging.getLogger(__name__)
_CRON_ACTION_TYPES = frozenset({  "backup", "command", "inspection", "script_run", "server_check", "health_check",  "bgp_neighbors", "ospf_neighbors", })
_JOB_COLS = (
    "id, name, job_type, action_type, cron_expr, scheduled_at, device_scope, device_filter, "
    "commands, script_id, is_config, config_reason, enabled, status, approved_by, approved_at, "
    "last_run_at, last_run_status, run_count, use_admin_creds, created_by, updated_by, "
    "created_at, updated_at, deleted_at, created_by_id, tenant_id, script_sha256, "
    "authorization_manifest_hash, authorization_mode, current_authorization_grant_id"
)
_FUTURE_DELTAS = { "1h": timedelta(hours=1), "4h": timedelta(hours=4), "12h": timedelta(hours=12),  "1d": timedelta(days=1), "3d": timedelta(days=3),}
_SYSTEM_JOB_CATALOG = {
    "daily_backup": {
        "name_zh": "配置自动备份", "name_en": "Scheduled Config Backup",
        "description_zh": "每日扫描所有在线网络设备，自动抓取运行配置并归档到备份中心。",
        "description_en": "Daily collection of running-config across all online network devices, archived in the Backup Center.",
        "category": "collection", "action_type": "backup", "deep_link": "/config/schedule",
    },
    "inspection_scheduler": {
        "name_zh": "周期巡检 (主发条引擎)", "name_en": "Inspection Master Daemon",
        "description_zh": "内置主调度器，按周期轮询并触发左侧导航栏【巡检计划】中用户自定义的各设备巡检策略。",
        "description_en": "Master daemon polling and triggering active user-defined inspection plans on schedule.",
        "category": "collection", "action_type": "inspection", "deep_link": "/automation/schedule",
    },
    "password_rotation_sweep": {
        "name_zh": "凭据轮换扫描", "name_en": "Password Rotation Sweep",
        "description_zh": "每日凌晨检查到期凭据，并按策略执行自动轮换。",
        "description_en": "Daily scan for expiring credentials with policy-driven rotation.",
        "category": "security", "action_type": "password_rotation", "deep_link": "/credentials",
    },
}

class CronPreviewRequest(BaseModel):
    cron_expr: str = Field(..., min_length=1, max_length=120)

def _actor_id(user: dict) -> str:
    return str(user.get("user_id") or user.get("id") or "").strip()

def _actor_tenant(user: dict) -> str:
    return tenant_id_for_write(user=user)

def _authorize_job(user: dict, row: dict, action: str) -> None:
    try:
        authorize_job_resource(user, row, action)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

def _can_update_job(user: dict | None, row: dict) -> bool:
    if user is None or row.get("deleted_at"):
        return False
    try:
        _authorize_job(user, row, "update")
        return True
    except HTTPException:
        return False

def _format_job_row(row, *, conn=None, user: dict | None = None) -> dict:
    d = dict(row)
    d["updated_by"] = str(d.get("updated_by") or d.get("created_by") or "system")
    d["updated_at"] = str(d.get("updated_at") or d.get("created_at") or "")
    d["check_items"] = ( [c.strip() for c in re.split(r"[,\n]", d["commands"]) if c.strip()]  if d.get("action_type") == "inspection" and d.get("commands") else [])
    if conn is not None and d.get("authorization_mode") != "system":
        grant = load_job_authorization_grant(conn, d)
        can_update = _can_update_job(user, d)
        if grant is not None:
            if user is not None:
                grant["allowed_actions"] = ["view", "update"] if can_update else ["view"]
            d["authorization_grant"] = grant
        elif d.get("status") == "reauthorization_required":
            d["authorization_grant"] = {
                "grant_id": "", "status": "reauthorization_required", "template_version": "",
                "manifest_hash": "", "valid_until": "", "max_runs": 0, "used_runs": 0,
                "remaining_runs": 0, "max_targets": 0, "ticket_source_type": "", "ticket_id": "",
                "ticket_number": "", "ticket_title": "", "change_order_id": "", "change_order_number": "",
                "allowed_actions": ["update"] if can_update else [],
            }
    return d

def _prepare_manifest(conn, source: dict, user: dict, operation: str, *, job_id: str | None = None, tenant_id: str | None = None) -> dict:
    script_id = str(source.get("script_id") or "").strip()
    eff_tenant = tenant_id if tenant_id is not None else tenant_id_for_write(user=user)
    try:
        op = str(operation).upper()
        grant_value = source.get("authorization_grant")
        if op in {"CREATE", "UPDATE", "ENABLE"}:
            grant_value = normalize_authorization_grant(grant_value)
            validate_authorization_grant_ticket(conn, grant_value, tenant_id=eff_tenant)
            assert_authorization_grant_link_access(conn, grant_value, user)
        elif not isinstance(grant_value, dict):
            grant_value = current_authorization_grant_input(conn, source)
        if isinstance(grant_value, dict):
            source = {**source, "authorization_grant": grant_value}
        script_sha, _ = script_snapshot(conn, script_id, require_released=op != "DELETE")
        return normalize_job_manifest( source, operation=operation, requester_id=_actor_id(user),  tenant_id=eff_tenant, script_sha256=script_sha, job_id=job_id,)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

def _require_job_collection_permission(user: dict, action: str) -> None:
    tenant_id = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and not tenant_id and not is_global_administrator(user):
        raise HTTPException(status_code=403, detail="当前账号未分配租户")
    if not authorize_resource(user, "scheduled_job", action, tenant_id=tenant_id):
        raise HTTPException(status_code=403, detail="当前账号没有计划作业资源权限")

def _visibility_where(user: dict) -> tuple[list[str], list]:
    where, params = ["deleted_at IS NULL"], []
    tenant_scope = tenant_scope_for_user(user)
    if tenant_scope:
        where.append("tenant_id = ?")
        params.append(tenant_scope)
    if not is_global_administrator(user) and user.get("role") != "Administrator":
        where.append("(created_by_id = ? OR authorization_mode = 'system')")
        params.append(_actor_id(user))
    return where, params

def _reject_skip_approval(payload: dict) -> None:
    if payload.get("skip_approval_verification") or payload.get("skip_approval"):
        raise HTTPException(status_code=400, detail="不支持跳过计划作业审批")

def _load_job(conn, job_id: str, *, for_update: bool = False, allow_deleted: bool = False) -> dict:
    row = conn.execute( f"SELECT {_JOB_COLS} FROM scheduled_jobs WHERE id = ?{' FOR UPDATE' if for_update else ''}", (job_id,),).fetchone()
    if not row or (not allow_deleted and row["deleted_at"]):
        raise HTTPException(status_code=404, detail="作业不存在")
    return dict(row)

def _validate_job_action(
    *, job_type: str, action_type: str, commands: str, script_id: str,
    is_config: int, config_reason: str, use_admin_creds: int, user: dict,
    cron_expr: str = "", scheduled_at: str = "", check_schedule: bool = False,
) -> None:
    checks = [
        (action_type == "nsot", 400, "NSOT 事实更新改为在资产 NSOT 页面手动触发；ARP 由系统采集任务处理"),
        (action_type == "arp_sweep", 400, "ARP sweep 由系统内置的有界采集作业管理"),
        (job_type == "cron" and action_type not in _CRON_ACTION_TYPES, 400, "定时作业支持：配置备份、BGP/OSPF 邻居采集、命令执行、自动化脚本、巡检及服务器检查"),
        (check_schedule and job_type == "cron" and not cron_expr, 400, "定时作业需要 cron 表达式"),
        (check_schedule and job_type == "once" and not scheduled_at, 400, "执行计划需要执行时间"),
        (action_type == "command" and not commands and not script_id, 400, "命令类型作业需要命令或脚本"),
        (action_type == "script_run" and not script_id, 400, "自动化变更作业需要选择一个已发布的脚本"),
        (action_type == "command" and bool(script_id) and bool(commands), 400, "命令执行作业只能选择直接命令或已发布脚本其中一种"),
        (action_type == "script_run" and bool(commands), 400, "自动化脚本作业的执行内容来自已发布脚本，不能再提交单独命令"),
        (bool(script_id) and action_type not in {"command", "script_run"}, 400, "脚本只能用于命令执行或自动化脚本作业"),
        (bool(is_config) and action_type not in {"command", "script_run"}, 400, "配置变更模式只能用于命令或脚本作业"),
        (bool(is_config) and not config_reason, 400, "配置变更作业必须填写变更原因"),
    ]
    for cond, code, msg in checks:
        if cond:
            raise HTTPException(status_code=code, detail=msg)
    if use_admin_creds and not authorize_resource(user, "credential", "use", tenant_id=_actor_tenant(user) or None):
        raise HTTPException(status_code=403, detail="当前账号没有使用管理凭据的授权")

def _verify_and_consume_job_approval( manifest: dict, user: dict, token: str, code: str, *, missing_detail: str,) -> tuple[dict, str, str]:
    if not token or not code:
        raise HTTPException(status_code=400, detail=missing_detail)
    approval_type, binding_hash = scheduled_job_approval_type(manifest), manifest_hash(manifest)
    ok, err = verify_code(
        token, code, requester_id=_actor_id(user), requester_username=str(user.get("username") or ""),
        expected_approval_type=approval_type, expected_binding_hash=binding_hash,
    )
    if not ok:
        raise HTTPException(status_code=403, detail=err)
    record = consume_approval( token, requester_id=_actor_id(user), expected_approval_type=approval_type, expected_binding_hash=binding_hash,)
    if not record:
        raise HTTPException(status_code=403, detail="审批令牌无效、已过期或与当前作业内容不匹配")
    return record, approval_type, binding_hash

def _revoke_active_grant(conn, grant_id: str | None) -> None:
    if grant_id:
        conn.execute( "UPDATE scheduled_job_authorization_grants SET status = 'revoked', revoked_at = NOW() WHERE grant_id = ? AND status = 'active'",  (str(grant_id),),)

def _after_job_mutation(event_type: str, severity: str, summary: str, user: dict, request: Request, details: dict) -> None:
    log_audit_event(
        event_type=event_type, category="automation", severity=severity, status="success", summary=summary,
        actor_username=str(user.get("username") or "unknown"), actor_role=user.get("role", "Operator"),
        source_ip=request.client.host if request.client else None, details=details,
    )
    refresh_dynamic_scheduler()
    invalidate_read_cache("scheduled_jobs_future")

@router.post("/scheduled-jobs/cron-preview")
def preview_scheduled_job_cron(payload: CronPreviewRequest, user=require_role("Viewer")):
    """Return the next ten local scheduler fire times without creating a job."""
    _require_job_collection_permission(user, "view")
    expression = " ".join(payload.cron_expr.split())
    if len(expression.split()) != 5:
        raise HTTPException(status_code=400, detail="Cron 表达式必须包含 5 个字段")
    try:
        from apscheduler.triggers.cron import CronTrigger
        from core.scheduler_manager import scheduler
        trigger = CronTrigger.from_crontab(expression, timezone=scheduler.timezone)
        next_run, now, occurrences = None, datetime.now(scheduler.timezone), []
        for _ in range(10):
            next_run = trigger.get_next_fire_time(next_run, now)
            if next_run is None:
                break
            occurrences.append(next_run.isoformat())
            now = next_run + timedelta(microseconds=1)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Cron 表达式无效") from exc
    except Exception as exc:
        logger.warning("Unable to preview scheduled job cron: %s", type(exc).__name__)
        raise HTTPException(status_code=400, detail="Cron 表达式无效或无法计算") from exc
    return {"success": True, "data": {"occurrences": occurrences}}

@router.get("/scheduled-jobs")
def list_scheduled_jobs(
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    action_type: Annotated[Optional[str], Query(min_length=1, max_length=64)] = None,
    keyword: Annotated[str, Query(max_length=200)] = "",
    enabled: Annotated[Optional[int], Query(ge=0, le=1)] = None,
    page: int = 1,
    page_size: int = 20,
    user=require_role("Viewer"),
):
    _require_job_collection_permission(user, "view")
    conn = get_db_connection()
    try:
        where, params = _visibility_where(user)
        for col, val in (("job_type", job_type), ("status", status), ("enabled", enabled)):
            if val is not None and val != "":
                where.append(f"{col} = ?")
                params.append(val)
        kw = (keyword or "").strip().lower()
        if kw:
            pat = f"%{kw}%"
            where.append(
                "(LOWER(COALESCE(name, '')) LIKE ? OR LOWER(COALESCE(script_id, '')) LIKE ? "
                "OR LOWER(COALESCE(commands, '')) LIKE ? OR LOWER(COALESCE(device_filter, '')) LIKE ?)"
            )
            params.extend([pat, pat, pat, pat])
        counts_where = f"WHERE {' AND '.join(where)}" if where else ""
        action_counts = {
            str(r["action_type"] or ""): int(r["c"] or 0)
            for r in conn.execute( f"SELECT action_type, COUNT(*) AS c FROM scheduled_jobs {counts_where} GROUP BY action_type", tuple(params),).fetchall()
        }
        if action_type:
            where.append("action_type = ?")
            params.append(action_type)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        total = conn.execute(f"SELECT COUNT(*) AS c FROM scheduled_jobs {where_sql}", tuple(params)).fetchone()["c"]
        rows = conn.execute(
            f"SELECT {_JOB_COLS} FROM scheduled_jobs {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, page_size, (page - 1) * page_size),
        ).fetchall()
        return {"success": True, "data": {  "items": [_format_job_row(r) for r in rows], "total": total,  "page": page, "page_size": page_size, "action_counts": action_counts, }}
    finally:
        conn.close()

def _describe_trigger(trigger) -> str:
    try:
        return str(trigger)
    except Exception:
        return "unknown"

@router.get("/scheduled-jobs/system")
def list_system_scheduled_jobs(_user=require_role("Viewer")):
    _require_job_collection_permission(_user, "view")
    from core.scheduler_manager import scheduler
    try:
        jobs = scheduler.get_jobs()
    except Exception as exc:
        logger.warning("[SystemJobs] Could not list APScheduler jobs: %s", exc)
        jobs = []
    running_jobs = {j.id: j for j in jobs if not j.id.startswith("dyn_")}
    items = []
    for jid, meta in _SYSTEM_JOB_CATALOG.items():
        sjob = running_jobs.get(jid)
        if sjob is None:
            continue
        next_run = None
        try:
            if sjob.next_run_time:
                next_run = sjob.next_run_time.isoformat()
        except Exception:
            pass
        items.append({"id": jid, **meta, "trigger": _describe_trigger(sjob.trigger), "next_run_at": next_run})
    return {"success": True, "data": {"items": items, "total": len(items)}}

def _parse_local_dt(value: Optional[str], default: datetime) -> datetime:
    if not value:
        return default
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
    except Exception:
        return default

@router.get("/scheduled-jobs/future")
def list_future_execution_plans(
    time_range: str = "1d",
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    query: Optional[str] = None,
    page: Optional[int] = Query(default=None, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=100),
    user=require_role("Viewer"),
):
    _require_job_collection_permission(user, "view")
    paged = page is not None or page_size is not None
    safe_page, safe_size = page or 1, page_size or 20
    cache_key = "|".join((
        _actor_id(user), str(tenant_scope_for_user(user) or ""),
        time_range or "", start_time or "", end_time or "", query or "",
        "paged" if paged else "legacy", str(safe_page) if paged else "", str(safe_size) if paged else "",
    ))
    hit, cached = read_cache.get("scheduled_jobs_future", cache_key)
    if hit:
        return cached
    start_dt = _parse_local_dt(start_time, datetime.now())
    end_dt = _parse_local_dt(end_time, start_dt + timedelta(days=1)) if time_range == "custom" and end_time else start_dt + _FUTURE_DELTAS.get(time_range, timedelta(days=1))
    conn = get_db_connection()
    try:
        where, params = _visibility_where(user)
        where.append("enabled = 1")
        if query:
            where.append("name LIKE ?")
            params.append(f"%{query}%")
        jobs = conn.execute(f"SELECT {_JOB_COLS} FROM scheduled_jobs WHERE {' AND '.join(where)}", tuple(params)).fetchall()
        future_runs = []
        for job in jobs:
            job_dict = _format_job_row(job)
            if job["job_type"] == "once" and job["scheduled_at"]:
                try:
                    run_dt = datetime.fromisoformat(job["scheduled_at"])
                    if start_dt <= run_dt <= end_dt:
                        future_runs.append({**job_dict, "job_id": job["id"], "run_at": run_dt.isoformat()})
                except Exception:
                    pass
            elif job["job_type"] == "cron" and job["cron_expr"]:
                try:
                    from croniter import croniter
                    parts = job["cron_expr"].strip().split()
                    it = croniter(" ".join(parts[:5]) if len(parts) > 5 else " ".join(parts), start_dt)
                    for _ in range(100):
                        nxt = it.get_next(datetime)
                        if nxt > end_dt:
                            break
                        future_runs.append({**job_dict, "job_id": job["id"], "run_at": nxt.isoformat()})
                except Exception as exc:
                    logger.error("Error parsing cron expression '%s' for job '%s': %s", job["cron_expr"], job["name"], exc)
        future_runs.sort(key=lambda x: (x["run_at"], str(x.get("job_id") or "")))
        if paged:
            offset = (safe_page - 1) * safe_size
            data = {"items": future_runs[offset:offset + safe_size], "total": len(future_runs), "page": safe_page, "page_size": safe_size}
        else:
            data = future_runs
        response = {"success": True, "data": data}
        read_cache.set("scheduled_jobs_future", cache_key, response, SCHEDULED_JOBS_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()

@router.post("/scheduled-jobs")
def create_scheduled_job(request: Request, payload: dict = Body(...), user=require_role("Operator")):
    _require_job_collection_permission(user, "create")
    _reject_skip_approval(payload)
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="作业名称不能为空")
    job_type = str(payload.get("job_type") or "cron").strip()
    action_type = str(payload.get("action_type") or payload.get("action") or "backup").strip()
    cron_expr, scheduled_at = str(payload.get("cron_expr") or "").strip(), str(payload.get("scheduled_at") or "").strip()
    device_scope = str(payload.get("device_scope") or (payload.get("scope") or {}).get("type") or "all").strip()
    raw_filter = payload.get("device_filter", (payload.get("scope") or {}).get("filter", ""))
    commands = str(payload.get("commands") or "").strip()
    check_items = payload.get("check_items")
    if action_type == "inspection" and isinstance(check_items, list) and check_items:
        commands = ",".join(str(i).strip() for i in check_items if str(i).strip())
    script_id = str(payload.get("script_id") or "").strip()
    is_config, use_admin_creds = int(bool(payload.get("is_config"))), int(bool(payload.get("use_admin_creds")))
    config_reason = str(payload.get("config_reason") or "").strip()
    _validate_job_action(
        job_type=job_type, action_type=action_type, commands=commands, script_id=script_id,
        is_config=is_config, config_reason=config_reason, use_admin_creds=use_admin_creds,
        user=user, cron_expr=cron_expr, scheduled_at=scheduled_at, check_schedule=True,
    )
    job_id, actor = str(uuid.uuid4()), str(user.get("username") or "unknown")
    conn = get_db_connection()
    try:
        source = {
            **payload, "operation": "CREATE", "job_id": "", "job_type": job_type, "name": name,
            "action": action_type, "cron_expr": cron_expr, "scheduled_at": scheduled_at,
            "scope": {"type": device_scope, "filter": raw_filter}, "commands": commands,
            "check_items": check_items if isinstance(check_items, list) else [],
            "script_id": script_id, "is_config": is_config, "use_admin_creds": use_admin_creds,
            "enabled": bool(payload.get("enabled", True)), "config_reason": config_reason,
        }
        manifest = _prepare_manifest(conn, source, user, "CREATE")
        approved_exec = {**manifest, "operation": "EXECUTION", "job_id": job_id, "enabled": True}
        persisted = {
            "id": job_id, "name": name, "job_type": manifest["job_type"], "action_type": manifest["action"],
            "cron_expr": manifest["cron_expr"], "scheduled_at": manifest["scheduled_at"],
            "device_scope": manifest["scope"]["type"], "device_filter": manifest["scope"]["filter"],
            "commands": manifest["commands"], "script_id": manifest["script_id"],
            "is_config": manifest["is_config"], "config_reason": manifest["config_reason"],
            "use_admin_creds": manifest["use_admin_creds"], "enabled": int(bool(manifest["enabled"])),
            "created_by_id": _actor_id(user), "tenant_id": _actor_tenant(user),
            "authorization_grant": manifest.get("authorization_grant"),
        }
        exec_manifest = execution_snapshot(conn, persisted)
        exec_hash = manifest_hash(exec_manifest)
        if exec_hash != manifest_hash(approved_exec):
            raise HTTPException(status_code=409, detail="审批内容与计划作业执行快照不一致，请重新申请审批")
        approval_record, approval_type, binding_hash = _verify_and_consume_job_approval(
            manifest, user, str(payload.get("approval_token") or "").strip(),
            str(payload.get("approval_code") or "").strip(),
            missing_detail="创建计划作业必须提供已验证的审批凭据",
        )
        now = datetime.now().isoformat()
        approver = approval_record.get("approver_username") or approval_record.get("approver", "")
        conn.execute(
            """INSERT INTO scheduled_jobs
               (id, name, job_type, action_type, cron_expr, scheduled_at,
                device_scope, device_filter, commands, script_id,
                is_config, config_reason, use_admin_creds, enabled, status,
                approved_by, approved_at, created_by, updated_by, created_at, updated_at,
                created_by_id, tenant_id, script_sha256,
                authorization_manifest_hash, authorization_mode)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, ?,?,?,?,?,?,?,?,?,?,'snapshot')""",
            (
                job_id, name, manifest["job_type"], manifest["action"], manifest["cron_expr"],
                manifest["scheduled_at"], manifest["scope"]["type"], manifest["scope"]["filter"],
                manifest["commands"], manifest["script_id"], manifest["is_config"], manifest["config_reason"],
                manifest["use_admin_creds"], int(bool(manifest["enabled"])),
                "approved" if manifest["enabled"] else "disabled", approver, now, actor, actor, now, now,
                _actor_id(user), _actor_tenant(user), manifest.get("script_sha256", ""), exec_hash,
            ),
        )
        grant = create_authorization_grant(
            conn, job_id=job_id, owner_id=_actor_id(user), tenant_id=_actor_tenant(user),
            manifest=exec_manifest, approved_by_id=str(approval_record.get("approver_id") or ""),
        )
        conn.execute("UPDATE scheduled_jobs SET current_authorization_grant_id = ? WHERE id = ?", (grant["grant_id"], job_id))
        if not bool(manifest.get("enabled", True)):
            _revoke_active_grant(conn, grant["grant_id"])
        conn.commit()
        _after_job_mutation(
            "SCHEDULED_JOB_CREATED", "high", f"Created scheduled job '{name}' (type={manifest['job_type']})",
            user, request, {
                "job_id": job_id, "job_type": manifest["job_type"], "action_type": manifest["action"],
                "approved_by": approver, "approval_type": approval_type,
                "approval_manifest_hash": binding_hash, "execution_manifest_hash": exec_hash,
                "tenant_id": _actor_tenant(user),
            },
        )
        return {"success": True, "data": {"id": job_id}, "message": "作业已创建并通过审批"}
    finally:
        conn.close()

@router.put("/scheduled-jobs/{job_id}/toggle")
def toggle_scheduled_job(job_id: str, request: Request, payload: dict = Body(...), user=require_role("Operator")):
    enabled = bool(payload.get("enabled", True))
    _reject_skip_approval(payload)
    conn = get_db_connection()
    try:
        current = _load_job(conn, job_id, for_update=True)
        _authorize_job(user, current, "enable" if enabled else "disable")
        op = "ENABLE" if enabled else "DISABLE"
        manifest = _prepare_manifest(
            conn, merge_job_source(current, {**payload, "enabled": enabled}, op), user, op,
            job_id=job_id, tenant_id=str(current.get("tenant_id") or ""),
        )
        approval_record, _, binding_hash = _verify_and_consume_job_approval(
            manifest, user, str(payload.get("approval_token") or "").strip(),
            str(payload.get("approval_code") or "").strip(),
            missing_detail="计划作业启停必须提供已验证的审批凭据",
        )
        snapshot_hash = manifest_hash(execution_snapshot(conn, {**current, "enabled": int(enabled)}))
        grant = load_job_authorization_grant(conn, current)
        if enabled:
            if not grant or grant.get("status") != "active":
                raise HTTPException(status_code=409, detail="作业授权已撤销、到期或用尽，请编辑作业并重新审批")
            if grant.get("manifest_hash") != snapshot_hash:
                raise HTTPException(status_code=409, detail="作业内容与授权不一致，请编辑作业并重新审批")
            if datetime.fromisoformat(str(grant.get("valid_until") or "").replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                raise HTTPException(status_code=409, detail="作业授权已到期，请编辑作业并重新审批")
            if int(grant.get("max_runs") or 0) > 0 and int(grant.get("remaining_runs") or 0) <= 0:
                raise HTTPException(status_code=409, detail="作业授权次数已用完，请编辑作业并重新审批")
        now = datetime.now().isoformat()
        conn.execute(
            """UPDATE scheduled_jobs SET enabled = ?, status = ?, updated_at = ?, updated_by = ?,
                  authorization_manifest_hash = ?, authorization_mode = 'snapshot',
                  approved_by = ?, approved_at = ? WHERE id = ?""",
            (int(enabled), "approved" if enabled else "disabled", now, str(user.get("username") or "unknown"),
             snapshot_hash, (approval_record or {}).get("approver_username", ""), now, job_id),
        )
        if not enabled:
            _revoke_active_grant(conn, current.get("current_authorization_grant_id"))
        conn.commit()
        _after_job_mutation(
            "SCHEDULED_JOB_ENABLED" if enabled else "SCHEDULED_JOB_DISABLED",
            "high" if enabled else "medium",
            f"{'Enabled' if enabled else 'Disabled'} scheduled job '{current.get('name')}'",
            user, request, {
                "job_id": job_id, "manifest_hash": binding_hash,
                "execution_manifest_hash": snapshot_hash,
                "approved_by": (approval_record or {}).get("approver_username"),
            },
        )
        return {"success": True, "message": "已更新"}
    finally:
        conn.close()

@router.delete("/scheduled-jobs/{job_id}")
def delete_scheduled_job(
    job_id: str, request: Request, payload: dict = Body(default={}),
    approval_token: Optional[str] = None, approval_code: Optional[str] = None,
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        current = _load_job(conn, job_id, for_update=True)
        _authorize_job(user, current, "delete")
        _reject_skip_approval(payload or {})
        manifest = _prepare_manifest( conn, job_manifest_source_from_row(current, "DELETE"), user, "DELETE",  job_id=job_id, tenant_id=str(current.get("tenant_id") or ""),)
        token = str((payload or {}).get("approval_token") or approval_token or "").strip()
        code = str((payload or {}).get("approval_code") or (payload or {}).get("code") or approval_code or "").strip()
        approval_record, _, binding_hash = _verify_and_consume_job_approval( manifest, user, token, code, missing_detail="删除计划作业必须提供已验证的审批凭据",)
        conn.execute(
            "UPDATE scheduled_jobs SET enabled = 0, status = 'deleted', deleted_at = NOW(), updated_at = ?, updated_by = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), str(user.get("username") or "unknown"), job_id),
        )
        _revoke_active_grant(conn, current.get("current_authorization_grant_id"))
        conn.commit()
        _after_job_mutation(
            "SCHEDULED_JOB_DELETED", "medium", f"Deleted scheduled job '{current['name']}'",
            user, request, { "job_id": job_id, "job_name": current["name"], "manifest_hash": binding_hash,  "approved_by": approval_record.get("approver_username"),},
        )
        return {"success": True, "message": "已删除"}
    finally:
        conn.close()

@router.get("/scheduled-jobs/{job_id}")
def get_scheduled_job(job_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        job = _load_job(conn, job_id, allow_deleted=True)
        _authorize_job(user, job, "view")
        return {"success": True, "data": _format_job_row(job, conn=conn, user=user)}
    finally:
        conn.close()

@router.get("/scheduled-jobs/{job_id}/runs")
def get_scheduled_job_runs( job_id: str, page: int = Query(1, ge=1), per_page: int = Query(10, ge=1, le=100), user=require_role("Viewer"),):
    conn = get_db_connection()
    try:
        job = _load_job(conn, job_id, allow_deleted=True)
        _authorize_job(user, job, "view")
        result = list_scheduled_job_runs(conn, job_id=job_id, page=page, per_page=per_page)
        can_resolve = _can_update_job(user, job)
        for item in result["items"]:
            item["allowed_actions"] = ["resolve"] if can_resolve and item["status"] == "unknown" else []
        return {"success": True, "data": result}
    finally:
        conn.close()

@router.post("/scheduled-jobs/{job_id}/runs/{run_id}/resolve")
def resolve_scheduled_job_run(job_id: str, run_id: str, payload: dict = Body(...), user=require_role("Operator")):
    conn = get_db_connection()
    try:
        job = _load_job(conn, job_id, allow_deleted=True)
        if job.get("deleted_at"):
            raise HTTPException(status_code=409, detail="作业已删除，不能再修改运行记录")
        _authorize_job(user, job, "update")
        try:
            resolved = resolve_unknown_scheduled_job_run(
                conn, job_id=job_id, run_id=run_id,
                outcome=str(payload.get("outcome") or ""), note=str(payload.get("note") or ""), user=user,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        log_audit_event(
            event_type="SCHEDULED_JOB_RUN_RESOLVED", category="automation", severity="medium", status="success",
            summary=f"Recorded manual outcome for scheduled job '{job.get('name')}'",
            actor_username=str(user.get("username") or "unknown"), actor_role=user.get("role", "Operator"),
            details={"job_id": job_id, "run_id": run_id, "outcome": str(payload.get("outcome") or "")},
        )
        return {"success": True, "run": serialize_scheduled_job_run(resolved)}
    finally:
        conn.close()

@router.put("/scheduled-jobs/{job_id}")
def update_scheduled_job(job_id: str, request: Request, payload: dict = Body(...), user=require_role("Operator")):
    """Edit a job only after its exact proposed operation is approved."""
    _reject_skip_approval(payload)
    conn = get_db_connection()
    try:
        current = _load_job(conn, job_id, for_update=True)
        _authorize_job(user, current, "update")
        manifest = _prepare_manifest( conn, merge_job_source(current, payload, "UPDATE"), user, "UPDATE",  job_id=job_id, tenant_id=str(current.get("tenant_id") or ""),)
        _validate_job_action(
            job_type=manifest["job_type"], action_type=manifest["action"], commands=manifest["commands"],
            script_id=manifest["script_id"], is_config=manifest["is_config"],
            config_reason=manifest["config_reason"], use_admin_creds=manifest["use_admin_creds"], user=user,
        )
        approval_record, _, binding_hash = _verify_and_consume_job_approval(
            manifest, user, str(payload.get("approval_token") or "").strip(),
            str(payload.get("approval_code") or "").strip(),
            missing_detail="修改计划作业必须提供已验证的审批凭据",
        )
        now = datetime.now().isoformat()
        updates = {
            "name": manifest["name"], "action_type": manifest["action"], "job_type": manifest["job_type"],
            "cron_expr": manifest["cron_expr"], "scheduled_at": manifest["scheduled_at"],
            "device_scope": manifest["scope"]["type"], "device_filter": manifest["scope"]["filter"],
            "commands": manifest["commands"], "script_id": manifest["script_id"],
            "is_config": manifest["is_config"], "config_reason": manifest["config_reason"],
            "use_admin_creds": manifest["use_admin_creds"], "enabled": int(bool(manifest["enabled"])),
            "status": "approved" if manifest["enabled"] else "disabled",
            "approved_by": approval_record.get("approver_username") or "", "approved_at": now,
            "script_sha256": manifest["script_sha256"], "authorization_mode": "snapshot",
            "updated_by": str(user.get("username") or "unknown"), "updated_at": now,
        }
        exec_manifest = execution_snapshot(conn, {**current, **updates, "authorization_grant": manifest.get("authorization_grant")})
        exec_hash = manifest_hash(exec_manifest)
        updates["authorization_manifest_hash"] = exec_hash
        conn.execute( f"UPDATE scheduled_jobs SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?",  (*updates.values(), job_id),)
        grant = create_authorization_grant(
            conn, job_id=job_id, owner_id=str(current.get("created_by_id") or _actor_id(user)),
            tenant_id=str(current.get("tenant_id") or _actor_tenant(user)),
            manifest=exec_manifest, approved_by_id=str(approval_record.get("approver_id") or ""),
        )
        conn.execute("UPDATE scheduled_jobs SET current_authorization_grant_id = ? WHERE id = ?", (grant["grant_id"], job_id))
        conn.commit()
        _after_job_mutation(
            "SCHEDULED_JOB_UPDATED", "high", f"Updated scheduled job '{manifest['name']}' with verified approval",
            user, request, {
                "job_id": job_id, "manifest_hash": binding_hash, "execution_manifest_hash": exec_hash,
                "changed_fields": sorted(set(payload) - {"approval_token", "approval_code", "operation_manifest"}),
                "approved_by": approval_record.get("approver_username"), "tenant_id": _actor_tenant(user),
            },
        )
        return {"success": True, "message": "作业已成功更新（工单审批已校验）"}
    finally:
        conn.close()
