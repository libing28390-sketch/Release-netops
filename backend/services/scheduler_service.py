from contextlib import contextmanager
import asyncio, base64, json, logging, re, time, uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any
from core.crypto import decrypt_credential  # noqa: F401
from core.interface_utils import normalize_interface_name
from core.rbac import authorize_resource
from core.tenant_policy import TENANT_ISOLATION_ENABLED
from database import get_db_connection
from database.core import execute_values_batch
from services.automation_service import AutomationService
from services.collection_plan_service import explicit_collector_override, filter_devices, normalize_device_role, should_collect
from services.inspection_service import run_inspection
from services.network_access_limiter import limited_connect_handler
from services.playbook_output_service import cleanup_expired_playbook_outputs, protect_output
from services.scheduled_job_authorization import execution_snapshot, manifest_hash
from services.scheduled_job_run_service import claim_scheduled_job_run, finalize_scheduled_job_run
from services.snmp_collection_policy_service import is_snmp_collection_enabled
from services.vault_service import resolve_device_credentials

logger = logging.getLogger(__name__)
import threading
from fastapi import HTTPException

_PILOT_NO_DEVICE_IO_MODULES = frozenset({"cmdb", "dcim"})
_PAUSED_DYNAMIC_LOCK = threading.Lock()
_PAUSED_DYNAMIC_JOBS: dict[str, dict[str, Any]] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _lookup_catalog_task(task_id: str) -> Any | None:
    from core import entitlement_catalog
    by_id = getattr(entitlement_catalog, "BACKGROUND_TASKS_BY_ID", None)
    if by_id is None:
        return next((entry for entry in entitlement_catalog.BACKGROUND_TASKS if entry.task_id == task_id), None)
    return by_id.get(task_id)


def _record_paused_dynamic_job(
    job_id: str,
    *,
    action_type: str,
    stage: str,
    error_code: str,
    reason: str,
    message: str,
    policy_revision: int,
    required_modules: tuple[str, ...] = (),
    device_io: bool = True,
) -> dict[str, Any]:
    record = {
        "job_id": str(job_id),
        "action_type": str(action_type or ""),
        "stage": str(stage),
        "error_code": str(error_code),
        "reason": str(reason),
        "message": str(message),
        "policy_revision": int(policy_revision),
        "required_modules": list(required_modules),
        "device_io": bool(device_io),
        "paused_at": _utc_now_iso(),
    }
    with _PAUSED_DYNAMIC_LOCK:
        _PAUSED_DYNAMIC_JOBS[str(job_id)] = record
    logger.warning(
        "[SchedulerPolicy] Paused dynamic job %s (action=%s, stage=%s, code=%s, policy_revision=%s)",
        job_id,
        action_type or "unknown",
        stage,
        error_code,
        policy_revision,
    )
    return record


def get_paused_dynamic_jobs() -> dict[str, dict[str, Any]]:
    with _PAUSED_DYNAMIC_LOCK:
        return {k: dict(v) for k, v in _PAUSED_DYNAMIC_JOBS.items()}


def _check_catalog_task_entitlement(task_id: str, *, stage: str = "execute") -> tuple[bool, dict[str, Any]]:
    from core.license import enforce_license_for_action, get_license_status, get_live_policy_revision
    entry = _lookup_catalog_task(task_id)
    if entry is None:
        return False, {"error_code": "LICENSE_ACTION_UNCLASSIFIED", "reason": "unclassified_task", "policy_revision": 0, "message": f"Task '{task_id}' is not registered in the entitlement catalog"}
    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, {"error_code": "LICENSE_POLICY_STATE_UNAVAILABLE", "reason": "policy_state_unavailable", "policy_revision": -1, "message": "License policy state store is unavailable"}
    try:
        status = enforce_license_for_action(
            task_id,
            required_modules=tuple(entry.modules),
            device_io=bool(entry.device_io),
            write=True,
            actor="scheduler",
        )
        if live_rev > 0 and int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
            if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
                return False, {"error_code": "LICENSE_POLICY_REVISION_MISMATCH", "reason": "policy_revision_mismatch", "policy_revision": live_rev, "message": "License policy revision could not be confirmed"}
            if not any(status.has_module(m) for m in entry.modules):
                return False, {"error_code": "LICENSE_MODULE_DISABLED", "reason": "license_revoked", "policy_revision": live_rev, "message": f"Task '{task_id}' entitlement is not active"}
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        code = str(detail.get("code") or "LICENSE_MODULE_DISABLED")
        rev = int(detail.get("policy_revision") if detail.get("policy_revision") is not None else live_rev)
        return False, {"error_code": code, "reason": code.lower(), "policy_revision": rev, "message": str(detail.get("message") or code)}
    except Exception:
        return False, {"error_code": "LICENSE_POLICY_STATE_UNAVAILABLE", "reason": "policy_state_unavailable", "policy_revision": live_rev, "message": "Unable to verify license entitlement"}
    if entry.device_io and not any(m not in _PILOT_NO_DEVICE_IO_MODULES and status.has_module(m) for m in entry.modules):
        return False, {"error_code": "LICENSE_DEVICE_IO_BLOCKED", "reason": "device_io_disallowed_for_modules", "policy_revision": live_rev, "message": f"Task '{task_id}' device I/O is blocked under active license"}
    return True, {"policy_revision": live_rev, "task_id": task_id, "stage": stage}


def _resolve_scheduler_device_protocol(device: dict) -> str:
    raw = str(device.get("connection_method") or "").strip().lower()
    if raw in ("", "ssh"):
        return "ssh"
    return raw


def _check_dynamic_job_entitlement(
    job: dict,
    *,
    stage: str,
    run_id: str = "",
    device: dict | None = None,
    write: bool | None = None,
) -> tuple[bool, dict[str, Any]]:
    from core.device_access_policy import can_access_device
    from core.license import enforce_license_for_action, get_license_status, get_live_policy_revision
    jid = str(job.get("id") or "")
    raw_action = str(job.get("action_type") or "").strip().lower()
    task_id = f"dynamic_action:{raw_action}" if raw_action else ""
    entry = _lookup_catalog_task(task_id) if task_id else None
    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        rec = _record_paused_dynamic_job(
            jid,
            action_type=raw_action,
            stage=stage,
            error_code="LICENSE_POLICY_STATE_UNAVAILABLE",
            reason="policy_state_unavailable",
            message="License policy state store is unavailable",
            policy_revision=-1,
            required_modules=tuple(entry.modules) if entry is not None else (),
            device_io=bool(entry.device_io) if entry is not None else True,
        )
        return False, rec

    if entry is None:
        rec = _record_paused_dynamic_job(
            jid,
            action_type=raw_action,
            stage=stage,
            error_code="LICENSE_ACTION_UNCLASSIFIED",
            reason="unclassified_dynamic_action",
            message=f"Scheduled action '{raw_action or 'missing'}' is not registered in the entitlement catalog",
            policy_revision=live_rev,
            device_io=True,
        )
        return False, rec

    try:
        status = enforce_license_for_action(
            task_id,
            required_modules=tuple(entry.modules),
            device_io=bool(entry.device_io),
            write=True,
            actor=f"scheduler:{jid or 'unknown'}",
            correlation_id=run_id,
        )
        if live_rev > 0 and int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
            if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
                rec = _record_paused_dynamic_job(
                    jid,
                    action_type=raw_action,
                    stage=stage,
                    error_code="LICENSE_POLICY_REVISION_MISMATCH",
                    reason="policy_revision_mismatch",
                    message="License policy revision could not be confirmed",
                    policy_revision=live_rev,
                    required_modules=tuple(entry.modules),
                    device_io=bool(entry.device_io),
                )
                return False, rec
            if not any(status.has_module(m) for m in entry.modules):
                rec = _record_paused_dynamic_job(
                    jid,
                    action_type=raw_action,
                    stage=stage,
                    error_code="LICENSE_MODULE_DISABLED",
                    reason="license_revoked",
                    message=f"Scheduled action '{raw_action}' entitlement is not active",
                    policy_revision=live_rev,
                    required_modules=tuple(entry.modules),
                    device_io=bool(entry.device_io),
                )
                return False, rec
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        code = str(detail.get("code") or "LICENSE_MODULE_DISABLED")
        rev = int(detail.get("policy_revision") if detail.get("policy_revision") is not None else live_rev)
        rec = _record_paused_dynamic_job(
            jid,
            action_type=raw_action,
            stage=stage,
            error_code=code,
            reason=code.lower(),
            message=str(detail.get("message") or code),
            policy_revision=rev,
            required_modules=tuple(entry.modules),
            device_io=bool(entry.device_io),
        )
        return False, rec
    except Exception:
        rec = _record_paused_dynamic_job(
            jid,
            action_type=raw_action,
            stage=stage,
            error_code="LICENSE_POLICY_STATE_UNAVAILABLE",
            reason="policy_state_unavailable",
            message="Unable to verify license entitlement",
            policy_revision=live_rev,
            required_modules=tuple(entry.modules),
            device_io=bool(entry.device_io),
        )
        return False, rec

    if entry.device_io and not any(m not in _PILOT_NO_DEVICE_IO_MODULES and status.has_module(m) for m in entry.modules):
        rec = _record_paused_dynamic_job(
            jid,
            action_type=raw_action,
            stage=stage,
            error_code="LICENSE_DEVICE_IO_BLOCKED",
            reason="device_io_disallowed_for_modules",
            message=f"Scheduled action '{raw_action}' device I/O is blocked under active license",
            policy_revision=live_rev,
            required_modules=tuple(entry.modules),
            device_io=True,
        )
        return False, rec

    if device is not None and entry.device_io:
        proto = _resolve_scheduler_device_protocol(device)
        is_write = bool(job.get("is_config")) if write is None else bool(write)
        if not any(
            m not in _PILOT_NO_DEVICE_IO_MODULES and can_access_device(status, m, protocol=proto, write=is_write)
            for m in entry.modules
        ):
            rec = _record_paused_dynamic_job(
                jid,
                action_type=raw_action,
                stage=stage,
                error_code="DEVICE_PROTOCOL_DENIED",
                reason=f"protocol_not_allowed:{proto}",
                message=f"Scheduled action '{raw_action}' is not permitted for protocol '{proto}'",
                policy_revision=live_rev,
                required_modules=tuple(entry.modules),
                device_io=True,
            )
            return False, rec

    with _PAUSED_DYNAMIC_LOCK:
        _PAUSED_DYNAMIC_JOBS.pop(jid, None)
    return True, {"policy_revision": live_rev, "task_id": task_id, "modules": list(entry.modules), "device_io": bool(entry.device_io)}


def _mark_dynamic_job_paused(conn, job_id: str, info: dict[str, Any]) -> None:
    """Persist paused status without deleting the job or revoking its enabled flag."""
    try:
        conn.execute(
            "UPDATE scheduled_jobs SET status = 'paused_license', last_run_status = 'paused', updated_at = ? WHERE id = ?",
            (_utc_now_iso(), str(job_id)),
        )
        conn.commit()
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.debug("Could not persist paused status for scheduled job %s: %s", job_id, type(exc).__name__)


def _mark_dynamic_job_resumed(conn, job_id: str) -> None:
    try:
        conn.execute(
            "UPDATE scheduled_jobs SET status = 'active', updated_at = ? WHERE id = ? AND status = 'paused_license'",
            (_utc_now_iso(), str(job_id)),
        )
        conn.commit()
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.debug("Could not clear paused status for scheduled job %s: %s", job_id, type(exc).__name__)
_SAFE_TOPOLOGY_ERROR_CODES = frozenset({
    "collection_policy_disabled", "device_not_found", "device_offline", "credentials_incomplete",
    "platform_unsupported", "ssh_authentication_failed", "ssh_unreachable", "neighbor_parse_failed",
    "topology_discovery_failed", "discovery_cancelled", "discovery_skipped", "redis_publish_unconfirmed",
})
_SCHEDULED_JOB_COLS = (
    "id, name, job_type, action_type, cron_expr, scheduled_at, device_scope, device_filter, commands, script_id, "
    "is_config, config_reason, enabled, status, approved_by, approved_at, last_run_at, last_run_status, run_count, "
    "use_admin_creds, created_by, updated_by, created_at, updated_at, deleted_at, created_by_id, tenant_id, "
    "script_sha256, authorization_manifest_hash, authorization_mode, current_authorization_grant_id"
)
_DEVICE_SCOPE_COLS = "id, hostname, ip_address, platform, vendor, status, role, site, site_id, device_group_id, tenant_id, device_category"
_DEVICE_COLLECT_COLS = (
    f"{_DEVICE_SCOPE_COLS}, connection_method, management_port, username, password, normal_username, normal_password, "
    "admin_username, admin_password, enable_password, priv_username, auth_model, credential_source, vault_path, "
    "credential_id, admin_credential_id, snmp_credential_id, snmp_community, snmp_port, snmp_collection_enabled, "
    "collection_policy_json, ssh_algorithm_profile, platform_profile_id, platform_source, ssh_host_key_fingerprint, "
    "asset_id, vsys_id, ha_cluster_id, ha_role, base_mac"
)
_L3_ROLES = frozenset({"router", "gateway", "core", "dist", "distribution", "aggregation", "l3switch", "firewall", "load-balancer"})
_PROTOCOL_ORDER = ("bgp", "ospf", "eigrp", "isis", "rip")
_PROTOCOL_ALIASES = {"o": "ospf", "ospf": "ospf", "b": "bgp", "bgp": "bgp", "ebgp": "bgp", "ibgp": "bgp", "d": "eigrp", "eigrp": "eigrp", "i": "isis", "isis": "isis", "r": "rip", "rip": "rip"}
_VRF_BGP_CMD = {
    "cisco_ios": "show ip bgp vrf {vrf}", "cisco_nxos": "show bgp vrf {vrf} ipv4 unicast", "arista_eos": "show ip bgp vrf {vrf}",
    "huawei_vrp": "display bgp vpnv4 vpn-instance {vrf} routing-table", "h3c_comware": "display bgp vpnv4 vpn-instance {vrf} routing-table", "ruijie_rgos": "show ip bgp vrf {vrf}",
}
_IFACE_UPDATE_TEMPLATE = "(%s::text,%s::text,%s::text,%s::text,%s::integer,%s::real,%s::real,%s::text,%s::text,%s::integer,%s::text,%s::text,%s::boolean,%s::text)"

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

def _to_int(value: Any, default: int = 0) -> int:
    if value in (None, ""):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default

def _beijing_now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _update_job_last_run(conn, job_id: str, status: str, *, extra_set: str = "") -> None:
    conn.execute(f"UPDATE scheduled_jobs SET {f'{extra_set}, ' if extra_set else ''}last_run_at = ?, last_run_status = ?, run_count = run_count + 1 WHERE id = ?", (datetime.now().isoformat(), status, job_id))

def _resolve_owner_tenant(conn, job: dict) -> tuple[str, str]:
    c_by, c_id = str(job.get("created_by") or "system").strip() or "system", str(job.get("created_by_id") or "").strip()
    row = conn.execute("SELECT tenant_id, username FROM users WHERE id = ?", (c_id,)).fetchone() if c_id else None
    if not row and c_by:
        row = conn.execute("SELECT tenant_id, username FROM users WHERE username = ?", (c_by,)).fetchone()
    if row:
        c_by = str(row["username"] or c_by)
    return c_by, str((row["tenant_id"] if row is not None else job.get("tenant_id")) or "").strip()

def _insert_denied_playbook_execution(conn, *, execution_id: str, job_id: str, job_name: str, author: str, tenant_id: str, reason: str, now: str) -> None:
    conn.execute(
        "INSERT INTO playbook_executions (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, results_json, created_at, updated_at, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
        (execution_id, f"scheduled:{job_id}", job_name, "mixed", "[]", "{}", "denied", 0, author, 1, json.dumps({"authorization": {"status": "denied", "reason": reason}}, ensure_ascii=False), "{}", now, now, tenant_id),
    )

def _resolve_tag_device_ids(conn, raw_filter: Any, *, strict: bool = False) -> list[str]:
    try:
        cfg = json.loads(raw_filter) if isinstance(raw_filter, str) else raw_filter
    except (TypeError, ValueError):
        if strict:
            raise ValueError("Invalid tag device filter; refusing to widen scope")
        cfg = {}
    if not isinstance(cfg, dict):
        if strict:
            raise ValueError("Invalid tag device filter; refusing to widen scope")
        cfg = {}
    from services.tag_service import resolve_device_ids_by_condition_groups, resolve_device_ids_by_expression, resolve_device_ids_by_filter
    if isinstance(cfg.get("expression"), dict):
        return list(resolve_device_ids_by_expression(conn, cfg["expression"]))
    if isinstance(cfg.get("groups"), list):
        return list(resolve_device_ids_by_condition_groups(conn, cfg["groups"], cfg.get("exclude_tag_ids", [])))
    groups = cfg.get("include_groups")
    if groups is None:
        tids = cfg.get("tag_ids") or []
        groups = [[t] for t in tids] if cfg.get("match_mode") != "or" else ([tids] if tids else [])
    return list(resolve_device_ids_by_filter(conn, groups or [], cfg.get("exclude_tag_ids", [])))

def _fetch_online_devices(conn, device_ids: set[str] | None = None, *, cols: str = _DEVICE_COLLECT_COLS) -> list[dict]:
    if device_ids is not None:
        ids = [str(d) for d in device_ids if d]
        if not ids:
            return []
        rows = conn.execute(f"SELECT {cols} FROM devices WHERE status = 'online' AND id IN ({','.join('?' for _ in ids)})", tuple(ids)).fetchall()
    else:
        rows = conn.execute(f"SELECT {cols} FROM devices WHERE status = 'online'").fetchall()
    return [dict(r) for r in rows]

def _build_netmiko_device(device: dict, platform: str, platform_map: dict[str, str]) -> tuple[dict, str]:
    from drivers.ssh_compat import build_netmiko_compatibility_kwargs
    creds = resolve_device_credentials(device)
    en_pw = creds.get("enable_password") or ""
    params = {
        "device_type": platform_map.get(platform, "cisco_ios"), "host": device.get("ip_address"),
        "username": creds.get("normal_username") or creds.get("username") or "",
        "password": creds.get("normal_password") or creds.get("password") or "",
        "port": _to_int(device.get("management_port") or device.get("port"), 22), "fast_cli": True,
        **build_netmiko_compatibility_kwargs(profile=device.get("ssh_algorithm_profile")),
        **({"secret": en_pw} if en_pw else {}),
    }
    return params, en_pw

def _delete_by_pairs(conn, table: str, col1: str, col2_expr: str, pairs: list[tuple[str, str]]) -> None:
    for i in range(0, len(pairs), 500):
        chunk = pairs[i:i + 500]
        conn.execute(f"DELETE FROM {table} WHERE ({col1}, {col2_expr}) IN ({','.join('(?, ?)' for _ in chunk)})", tuple(v for p in chunk for v in p))

def _safe_topology_error_code(value: object, fallback: str = "topology_discovery_failed") -> str:
    code = str(value or "").strip().lower()
    return code if code in _SAFE_TOPOLOGY_ERROR_CODES else fallback

def _normalize_topology_device_result(device_id: str, result: object) -> dict:
    from services.topology_service import topology_error_code
    if isinstance(result, BaseException):
        return {"device_id": device_id, "status": "failed", "error_code": _safe_topology_error_code(topology_error_code(result) if isinstance(result, Exception) else "discovery_cancelled")}
    if result is None:
        return {"device_id": device_id, "status": "skipped", "error_code": "discovery_skipped"}
    if not isinstance(result, dict):
        return {"device_id": device_id, "status": "failed", "error_code": "topology_discovery_failed"}
    rep = str(result.get("status") or "").strip().lower()
    if rep in {"failed", "skipped"}:
        err = _safe_topology_error_code(result.get("error_code"), fallback="")
        return {"device_id": device_id, "status": rep, **({"error_code": err} if err else {})}
    cs = str(result.get("collection_status") or (rep if rep in {"success", "no_neighbors"} else "")).strip().lower()
    if cs not in {"success", "no_neighbors"}:
        return {"device_id": device_id, "status": "failed", "error_code": _safe_topology_error_code(result.get("error_code"))}
    rok = result.get("redis_publish_confirmed") is True
    return {"device_id": device_id, "status": cs if rok else "partial", "collection_status": cs, "redis_publish_confirmed": rok, **({} if rok else {"error_code": "redis_publish_unconfirmed"})}

def _aggregate_topology_device_results(device_results: list[dict], *, link_rebuild_error_code: str | None = None) -> dict:
    comp = sum(i.get("status") in {"success", "no_neighbors"} for i in device_results)
    return {
        "status": "complete" if (comp == len(device_results) and not link_rebuild_error_code) else "partial",
        "devices_total": len(device_results), "devices_complete": comp,
        "devices_failed": sum(i.get("status") == "failed" for i in device_results),
        "devices_skipped": sum(i.get("status") == "skipped" for i in device_results),
        "devices_partial": sum(i.get("status") == "partial" for i in device_results),
        "redis_publish_unconfirmed": sum(i.get("error_code") == "redis_publish_unconfirmed" for i in device_results),
        "device_results": device_results,
        **({"link_rebuild_error_code": _safe_topology_error_code(link_rebuild_error_code)} if link_rebuild_error_code else {}),
    }

def _pending_topology_summary(topology_devices: list[dict], skipped_devices: list[dict]) -> dict:
    res = [{"device_id": str(d.get("id") or ""), "status": "skipped", "error_code": "collection_policy_disabled"} for d in skipped_devices] + [{"device_id": str(d.get("id") or ""), "status": "pending"} for d in topology_devices]
    return {"status": "pending", "devices_total": len(res), "devices_complete": 0, "devices_failed": 0, "devices_skipped": len(skipped_devices), "devices_partial": 0, "devices_pending": len(topology_devices), "redis_publish_unconfirmed": 0, "device_results": res}

async def _run_topology_discovery_batch(topology_devices: list[dict], skipped_devices: list[dict], discover_device, rebuild_links) -> dict:
    gathered = await asyncio.gather(*(discover_device(str(d["id"])) for d in topology_devices), return_exceptions=True) if topology_devices else []
    dev_res = [{"device_id": str(d.get("id") or ""), "status": "skipped", "error_code": "collection_policy_disabled"} for d in skipped_devices] + [_normalize_topology_device_result(str(d.get("id") or ""), r) for d, r in zip(topology_devices, gathered)]
    rebuild_err = None
    try:
        await asyncio.to_thread(rebuild_links)
    except Exception as exc:
        from services.topology_service import topology_error_code
        rebuild_err = _safe_topology_error_code(topology_error_code(exc))
        logger.error("Topology link rebuild failed (%s)", rebuild_err)
    summary = _aggregate_topology_device_results(dev_res, link_rebuild_error_code=rebuild_err)
    logger.info("[Scheduler Job] Topology discovery summary: %s", summary)
    return summary

def _select_nsot_scope_device_ids(job: dict, online_devices: list[dict], tagged_device_ids: set[str] | None = None) -> list[str]:
    online_ids = {str(d.get("id") or "") for d in online_devices if d.get("id")}
    scope, raw = str(job.get("device_scope") or "all").strip().lower(), job.get("device_filter") or ""
    if scope == "all":
        sel = online_ids
    elif scope in {"site", "role"}:
        sel = {str(d.get("id") or "") for d in online_devices if str(d.get(scope) or "") == str(raw).strip()}
    elif scope == "composite":
        try:
            flts = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            logger.warning("Invalid composite filter for NSOT job; refusing to widen its target scope"); return []
        if not isinstance(flts, dict) or set(flts) - {"site", "role", "category", "platform"}:
            logger.warning("Invalid/unsupported composite filter for NSOT job; refusing to widen its target scope"); return []
        flts = {k: str(v).strip() for k, v in flts.items() if v is not None and str(v).strip()}
        if not flts:
            logger.warning("Empty composite filter for NSOT job; refusing to target all devices"); return []
        sel = {str(d["id"]) for d in online_devices if d.get("id") and all(str({"site": d.get("site") or d.get("site_id") or "", "role": d.get("role") or "", "category": d.get("category") or d.get("device_category") or ("Server" if "server" in str(d.get("role") or "").lower() else "Network"), "platform": d.get("platform") or ""}[k]) == v for k, v in flts.items())}
    elif scope in {"tag", "tags"}:
        sel = tagged_device_ids or set()
    elif scope == "ip":
        ips = {i.strip() for i in re.split(r"[,\n;]+", str(raw)) if i.strip()}
        sel = {str(d["id"]) for d in online_devices if d.get("id") and str(d.get("ip_address") or "") in ips}
    elif scope in {"ids", "device_ids"}:
        sel = {i.strip() for i in re.split(r"[,\n;]+", str(raw)) if i.strip()}
    else:
        logger.warning("Unknown NSOT Automation device scope '%s'; no devices will be collected", scope); return []
    return sorted(sel & online_ids)

def _resolve_nsot_target_device_ids(job: dict, conn) -> list[str]:
    tid = str(job.get("tenant_id") or "").strip()
    if job.get("authorization_mode") != "system" and TENANT_ISOLATION_ENABLED:
        if not tid:
            raise ValueError("Scheduled NSOT job has no tenant boundary")
        rows = conn.execute(f"SELECT {_DEVICE_SCOPE_COLS} FROM devices WHERE status = 'online' AND tenant_id = ?", (tid,)).fetchall()
    else:
        rows = conn.execute(f"SELECT {_DEVICE_SCOPE_COLS} FROM devices WHERE status = 'online'").fetchall()
    scope = str(job.get("device_scope") or "all").strip().lower()
    return _select_nsot_scope_device_ids(job, [dict(r) for r in rows], set(_resolve_tag_device_ids(conn, job.get("device_filter") or "")) if scope in {"tag", "tags"} else None)

def _is_builtin_arp_sweep_job(job: dict) -> bool:
    return bool(
        job.get("authorization_mode") == "system" and str(job.get("id") or "") == "arp-daily-sweep"
        and str(job.get("name") or "") == "ARP 表每日分批采集" and str(job.get("job_type") or "") == "cron"
        and str(job.get("action_type") or "") == "arp_sweep" and str(job.get("cron_expr") or "") == "0 2 * * *"
        and str(job.get("device_scope") or "") == "all" and not any(str(job.get(k) or "").strip() for k in ("device_filter", "commands", "script_id"))
        and not bool(job.get("is_config")) and not bool(job.get("use_admin_creds")) and str(job.get("created_by") or "") == "system"
    )

def _authorize_scheduled_job_run(conn, job: dict) -> dict | None:
    if job.get("authorization_mode") == "system":
        if _is_builtin_arp_sweep_job(job):
            return None
        raise PermissionError("System job identity does not match the built-in ARP sweep")
    if job.get("authorization_mode") != "snapshot":
        raise PermissionError("Scheduled job requires re-authorization before execution")
    tid = str(job.get("tenant_id") or "").strip()
    if not str(job.get("created_by_id") or "").strip() or (TENANT_ISOLATION_ENABLED and not tid):
        raise PermissionError("Scheduled job owner or tenant is missing")
    orow = conn.execute("SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE id = ?", (job.get("created_by_id"),)).fetchone()
    if not orow:
        raise PermissionError("Scheduled job owner no longer exists")
    owner = dict(orow)
    if owner.get("status") != "active":
        raise PermissionError("Scheduled job owner is inactive")
    if TENANT_ISOLATION_ENABLED and str(owner.get("tenant_id") or "") != tid:
        raise PermissionError("Scheduled job owner no longer belongs to its tenant")
    if not authorize_resource(owner, "scheduled_job", "execute", tenant_id=tid or None):
        raise PermissionError("Scheduled job owner no longer has execution authorization")
    try:
        chash = manifest_hash(execution_snapshot(conn, job))
    except Exception as exc:
        raise PermissionError(f"Scheduled job content is no longer valid: {exc}") from exc
    if not chash or chash != str(job.get("authorization_manifest_hash") or ""):
        raise PermissionError("Scheduled job content changed after approval")
    atype, cmds, sid = str(job.get("action_type") or ""), str(job.get("commands") or "").strip(), str(job.get("script_id") or "").strip()
    if atype not in {"backup", "inspection", "server_check", "health_check", "nsot", "command", "script_run"}:
        raise PermissionError("Scheduled action has no approved execution policy")
    if atype == "command" and bool(cmds) == bool(sid):
        raise PermissionError("Command job must contain exactly one approved command source")
    if atype == "script_run" and (not sid or cmds):
        raise PermissionError("Script job must use exactly one approved published script")
    if sid and atype not in {"command", "script_run"}:
        raise PermissionError("Published scripts can only be used by command or script jobs")
    if bool(job.get("is_config")):
        if atype not in {"command", "script_run"}:
            raise PermissionError("Configuration-change mode requires a command or script job")
        if not str(job.get("config_reason") or "").strip():
            raise PermissionError("Configuration-change job has no approved change reason")
    if bool(job.get("use_admin_creds")) and not authorize_resource(owner, "credential", "use", tenant_id=tid or None):
        raise PermissionError("Scheduled job owner no longer has privileged credential authorization")
    return owner

def _authorize_scheduled_job_targets(conn, owner: dict, job: dict, device_ids: list[str]) -> dict[str, dict]:
    if not device_ids:
        return {}
    uids = list(dict.fromkeys(str(v) for v in device_ids if str(v)))
    dmap = {str(r["id"]): dict(r) for r in conn.execute(f"SELECT {_DEVICE_COLLECT_COLS} FROM devices WHERE id IN ({','.join('?' for _ in uids)})", uids).fetchall()}
    if len(dmap) != len(uids):
        raise PermissionError("One or more scheduled job targets no longer exist")
    jtid = str(job.get("tenant_id") or "")
    for did in uids:
        dev, tid = dmap[did], str(dmap[did].get("tenant_id") or "")
        if TENANT_ISOLATION_ENABLED and tid != jtid:
            raise PermissionError("Scheduled job target is outside its approved tenant")
        scope = {"tenant_id": tid, "site_id": dev.get("site_id") or dev.get("site"), "device_group_id": dev.get("device_group_id")}
        if not authorize_resource(owner, "scheduled_job", "execute", **scope):
            raise PermissionError(f"Owner no longer has scheduled execution access to device {did}")
        if job.get("use_admin_creds") and not authorize_resource(owner, "credential", "use", **scope):
            raise PermissionError(f"Owner no longer has privileged credential use access to device {did}")
    return dmap

def _scheduled_job_max_targets(conn, job: dict) -> int | None:
    if job.get("authorization_mode") == "system":
        return None
    gid = str(job.get("current_authorization_grant_id") or "").strip()
    if not gid:
        return 0
    row = conn.execute("SELECT max_targets FROM scheduled_job_authorization_grants WHERE grant_id = ? AND job_id = ?", (gid, str(job.get("id") or ""))).fetchone()
    return int(row["max_targets"] or 0) if row else 0

def _scheduled_occurrence_time(job_id: str, scheduled_for: datetime | str | None = None) -> datetime:
    if scheduled_for is not None:
        v = scheduled_for if isinstance(scheduled_for, datetime) else datetime.fromisoformat(str(scheduled_for).replace("Z", "+00:00"))
        return (v.astimezone() if v.tzinfo is None else v).astimezone(timezone.utc)
    from core.scheduler_manager import scheduler
    sched = scheduler.get_job(f"dyn_{job_id}")
    if sched is not None:
        trig = sched.trigger
        if getattr(trig, "run_date", None) is not None:
            v = trig.run_date
            return (v.replace(tzinfo=scheduler.timezone) if v.tzinfo is None else v).astimezone(timezone.utc)
        if callable(gp := getattr(trig, "get_prev_fire_time", None)) and (prev := gp(None, datetime.now(trig.timezone))) is not None:
            return prev.astimezone(timezone.utc)
    with _db() as conn:
        row = conn.execute("SELECT job_type, scheduled_at, cron_expr FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
        if row and str(row["job_type"] or "") == "once" and row["scheduled_at"]:
            v = datetime.fromisoformat(str(row["scheduled_at"]).replace("Z", "+00:00"))
            return (v.astimezone() if v.tzinfo is None else v).astimezone(timezone.utc)
        if row and str(row["job_type"] or "") == "cron" and row["cron_expr"]:
            try:
                from croniter import croniter
                tz = getattr(scheduler, "timezone", None) or datetime.now().astimezone().tzinfo
                prev = croniter(str(row["cron_expr"]).strip(), datetime.now(tz) + timedelta(seconds=1)).get_prev(datetime)
                return (prev.replace(tzinfo=tz) if prev.tzinfo is None else prev).astimezone(timezone.utc)
            except Exception as exc:
                logger.warning("Failed to compute previous cron occurrence for %s (%s): %s", job_id, row["cron_expr"], exc)
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)

def _normalized_scheduled_run_status(value: Any) -> str:
    return {"success": "succeeded", "succeeded": "succeeded", "partial": "partial_failure", "partial_failure": "partial_failure", "failed": "failed", "denied": "denied", "skipped": "skipped", "unknown": "unknown"}.get(str(value or "").strip().lower(), "unknown")

def _record_scheduled_job_claim_denial_in_history(claim: dict[str, Any]) -> None:
    job, run = dict(claim.get("job") or {}), dict(claim.get("run") or {})
    eid, jid = str(claim.get("run_id") or run.get("run_id") or "").strip(), str(job.get("id") or run.get("job_id") or "").strip()
    if not eid or not jid:
        return
    with _db() as conn:
        author, tid = _resolve_owner_tenant(conn, job)
        _insert_denied_playbook_execution(conn, execution_id=eid, job_id=jid, job_name=str(job.get("name") or run.get("job_name") or jid), author=author, tenant_id=tid, reason=str(claim.get("error") or run.get("error_summary") or "作业授权校验未通过"), now=datetime.now(timezone.utc).isoformat())
        conn.commit()

async def run_scheduled_automation_job(job_id: str, scheduled_for: datetime | str | None = None) -> dict:
    occ = _scheduled_occurrence_time(job_id, scheduled_for)
    with _db() as conn:
        row = conn.execute(f"SELECT {_SCHEDULED_JOB_COLS} FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return {"claimed": False, "status": "skipped", "reason": "job_not_found"}
        job_row = dict(row)
        entitled, ent_info = _check_dynamic_job_entitlement(job_row, stage="execute")
        if not entitled:
            _mark_dynamic_job_paused(conn, job_id, ent_info)
            return {
                "claimed": False,
                "status": "paused",
                "reason": ent_info["reason"],
                "error_code": ent_info["error_code"],
                "policy_revision": ent_info["policy_revision"],
                "summary": ent_info["message"],
            }
        if str(job_row.get("status") or "") == "paused_license" and bool(job_row.get("is_config")):
            return {
                "claimed": False,
                "status": "paused",
                "reason": "write_job_requires_reapproval_after_revocation",
                "error_code": "WRITE_JOB_NO_AUTO_REPLAY",
                "policy_revision": ent_info["policy_revision"],
                "summary": "Write job was paused by license revocation and will not auto-replay without re-approval",
            }
        try:
            ahash = manifest_hash(execution_snapshot(conn, job_row))
        except Exception as exc:
            ahash = ""
            logger.warning("Could not compute scheduled job approval snapshot for %s: %s", job_id, exc)
        claim = claim_scheduled_job_run(conn, job_id=job_id, scheduled_for=occ, authorized_manifest_hash=ahash)
    if not claim.get("claimed"):
        if claim.get("status") == "denied":
            try:
                _record_scheduled_job_claim_denial_in_history(claim)
            except Exception:
                logger.exception("Could not project denied scheduled job run into execution history")
        return claim
    run_id, jsnap = str(claim["run_id"]), dict(claim.get("job") or {})
    try:
        res = await _run_scheduled_automation_job_body(job_id, run_id=run_id)
        res = res if isinstance(res, dict) else {}
        if res.get("status") == "paused":
            p_target = int(res.get("target_count") or 0)
            p_ok = int(res.get("success_count") or 0)
            p_fail = int(res.get("failed_count") or 0)
            with _db() as pconn:
                fin = finalize_scheduled_job_run(
                    pconn,
                    job=jsnap,
                    run_id=run_id,
                    status="partial_failure" if p_ok > 0 else "skipped",
                    target_count=p_target,
                    success_count=p_ok,
                    failed_count=p_fail,
                    summary=str(res.get("summary") or "Paused by license policy"),
                    error_code=str(res.get("error_code") or "LICENSE_MODULE_DISABLED"),
                    execution_id=str(res.get("execution_id") or run_id),
                    run_count_before=int(jsnap.get("run_count") or 0),
                )
                _mark_dynamic_job_paused(pconn, job_id, res)
            return {**fin, "status": "paused", "target_count": p_target, "success_count": p_ok, "failed_count": p_fail, "error_code": res.get("error_code"), "policy_revision": res.get("policy_revision")}
        out = (_normalized_scheduled_run_status(res.get("status")), int(res.get("target_count") or 0), int(res.get("success_count") or 0), int(res.get("failed_count") or 0), str(res.get("summary") or ""), str(res.get("execution_id") or run_id))
    except Exception as exc:
        logger.exception("Scheduled job %s run %s raised unexpectedly", job_id, run_id)
        out = ("unknown", 0, 0, 0, str(exc), run_id)
    with _db() as fconn:
        return finalize_scheduled_job_run(fconn, job=jsnap, run_id=run_id, status=out[0], target_count=out[1], success_count=out[2], failed_count=out[3], summary=out[4], execution_id=out[5], run_count_before=int(jsnap.get("run_count") or 0))

def _resolve_automation_device_ids(conn, job: dict) -> list[str]:
    tid = str(job.get("tenant_id") or "").strip()
    if TENANT_ISOLATION_ENABLED and not tid:
        raise PermissionError("Scheduled job has no tenant boundary")
    scope, filt, tc = job["device_scope"], job.get("device_filter") or "", (" AND tenant_id = ?" if TENANT_ISOLATION_ENABLED else "")
    if scope == "all":
        return [r["id"] for r in conn.execute("SELECT id FROM devices WHERE tenant_id = ?" if TENANT_ISOLATION_ENABLED else "SELECT id FROM devices", (tid,) if TENANT_ISOLATION_ENABLED else ()).fetchall()]
    if scope == "composite":
        try:
            comp = json.loads(filt or "{}")
        except (TypeError, ValueError):
            raise ValueError("Invalid composite device filter; refusing to widen scope")
        if not isinstance(comp, dict) or not comp or set(comp) - {"site", "role", "category", "platform"} or not any(str(v or "").strip() for v in comp.values()):
            raise ValueError("Empty or unsupported composite device filter; refusing to widen scope")
        conds, params = (["tenant_id = ?"], [tid]) if TENANT_ISOLATION_ENABLED else ([], [])
        for col in ("site", "role", "category", "platform"):
            if comp.get(col):
                conds.append(f"{col} = ?"); params.append(comp[col])
        return [r["id"] for r in conn.execute(f"SELECT id FROM devices WHERE {' AND '.join(conds)}", params).fetchall()]
    if scope in ("site", "role"):
        return [r["id"] for r in conn.execute(f"SELECT id FROM devices WHERE {scope} = ?{tc}", (filt, tid) if TENANT_ISOLATION_ENABLED else (filt,)).fetchall()]
    if scope in ("tag", "tags"):
        return _resolve_tag_device_ids(conn, filt, strict=True)
    if scope == "ip":
        ips = [i.strip() for i in filt.split(",") if i.strip()]
        return [r["id"] for r in conn.execute(f"SELECT id FROM devices WHERE ip_address IN ({','.join('?' for _ in ips)}){tc}", [*ips, tid] if TENANT_ISOLATION_ENABLED else ips).fetchall()] if ips else []
    return [i.strip() for i in filt.split(",") if i.strip()]

async def _run_scheduled_automation_job_body(job_id: str, *, run_id: str) -> dict:
    with _db() as conn:
        def _finish(st: str, *, extra_set: str = "", **ret) -> dict:
            _update_job_last_run(conn, job_id, st, extra_set=extra_set); conn.commit()
            return {"status": st, **ret}
        try:
            row = conn.execute(f"SELECT {_SCHEDULED_JOB_COLS} FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row or not row["enabled"]:
                return {"status": "skipped", "target_count": 0, "summary": "作业不存在或已停用"}
            job = dict(row)
            entitled, ent_info = _check_dynamic_job_entitlement(job, stage="execute", run_id=run_id)
            if not entitled:
                _mark_dynamic_job_paused(conn, job_id, ent_info)
                return {
                    "status": "paused",
                    "target_count": 0,
                    "execution_id": run_id,
                    "error_code": ent_info["error_code"],
                    "reason": ent_info["reason"],
                    "policy_revision": ent_info["policy_revision"],
                    "summary": ent_info["message"],
                }
            try:
                owner = _authorize_scheduled_job_run(conn, job)
            except PermissionError as exc:
                author, tid = _resolve_owner_tenant(conn, job)
                _insert_denied_playbook_execution(conn, execution_id=run_id, job_id=job_id, job_name=str(job.get("name") or job_id), author=author, tenant_id=tid, reason=str(exc), now=datetime.now().isoformat())
                logger.warning("[Scheduler] Refused unauthorized job %s: %s", job_id, exc)
                return _finish("denied", execution_id=run_id, summary=str(exc))
            atype = str(job.get("action_type") or "").strip().lower()
            if atype == "arp_sweep":
                if not _is_builtin_arp_sweep_job(job):
                    raise PermissionError("ARP sweep is reserved for the built-in bounded system job")
                try:
                    from services.ip_locator_service import run_arp_sweep
                    res = await asyncio.to_thread(run_arp_sweep)
                    dres = res.get("device_results") or []
                    ok_c = sum(1 for i in dres if i.get("success"))
                    return _finish("skipped" if res.get("skipped") else "success", target_count=int(res.get("eligible_devices") or 0), success_count=ok_c, failed_count=max(0, len(dres) - ok_c), execution_id=run_id, summary=f"ARP 分批采集：本批 {len(dres)} 台，新增/更新观测 {int(res.get('collected_entries') or 0)} 条")
                except Exception as exc:
                    logger.exception("[Scheduler] ARP sweep failed (%s)", job_id)
                    return _finish("failed", execution_id=run_id, summary=f"ARP sweep failed: {exc}")
            if atype == "nsot":
                return _finish("retired", extra_set="enabled = 0, status = 'disabled'", target_count=0, execution_id=run_id, summary="全量 NSOT 定时采集已下线；请在资产 NSOT 页面手动更新") | {"status": "skipped"}
            if atype in {"bgp_neighbors", "ospf_neighbors"}:
                proto = "bgp" if atype == "bgp_neighbors" else "ospf"
                try:
                    dids = _resolve_nsot_target_device_ids(job, conn)
                    if owner is not None:
                        _authorize_scheduled_job_targets(conn, owner, job, dids)
                except Exception as exc:
                    return _finish("denied", target_count=0, summary=str(exc))
                if not dids:
                    return _finish("skipped", target_count=0, summary="没有在线设备匹配已批准范围")
                max_t = _scheduled_job_max_targets(conn, job)
                if max_t is not None and max_t > 0 and len(dids) > max_t:
                    return _finish("denied", target_count=len(dids), summary=f"当前范围匹配 {len(dids)} 台设备，超过授权上限 {max_t} 台")
                try:
                    res = await asyncio.to_thread(sync_routing_neighbors_job, device_ids=set(dids), explicit_protocols={proto})
                    rst = "failed" if proto not in set(res.get("collected_protocols") or []) else ("partial" if int(res.get("failed_devices") or 0) > 0 else "success")
                    return _finish(rst, target_count=int(res.get("target_count") or len(dids)), success_count=int(res.get("updated_devices") or 0), failed_count=int(res.get("failed_devices") or 0), execution_id=run_id, summary=f"{proto.upper()} 邻居采集" + {"success": "成功", "partial": "部分成功", "failed": "失败或无有效快照"}[rst])
                except Exception as exc:
                    logger.exception("[Scheduler] %s neighbor collection failed: %s (%s)", proto.upper(), job["name"], job_id)
                    return _finish("failed", target_count=len(dids), failed_count=len(dids), execution_id=run_id, summary=f"{proto.upper()} 邻居采集失败: {exc}")
            dmap = _authorize_scheduled_job_targets(conn, owner or {}, job, _resolve_automation_device_ids(conn, job))
            dids = list(dmap.keys())
            max_t = _scheduled_job_max_targets(conn, job)
            if max_t is not None and max_t > 0 and len(dids) > max_t:
                return _finish("denied", target_count=len(dids), summary=f"当前范围匹配 {len(dids)} 台设备，超过授权上限 {max_t} 台")
            if not dids:
                return _finish("skipped", target_count=0, summary="没有设备匹配已批准范围")
            if job["action_type"] == "inspection":
                insp_entitled, insp_info = _check_dynamic_job_entitlement(job, stage="execute_inspection", run_id=run_id, write=False)
                if not insp_entitled:
                    _mark_dynamic_job_paused(conn, job_id, insp_info)
                    return {
                        "status": "paused",
                        "target_count": len(dids),
                        "success_count": 0,
                        "failed_count": 0,
                        "execution_id": run_id,
                        "error_code": insp_info["error_code"],
                        "reason": insp_info["reason"],
                        "policy_revision": insp_info["policy_revision"],
                        "summary": insp_info["message"],
                    }
                citems = [c.strip() for c in re.split(r"[,\n]", job["commands"]) if c.strip()] if (not job.get("script_id") and job["commands"]) else None
                insp = await asyncio.get_event_loop().run_in_executor(None, lambda: run_inspection(scope_type="devices", scope_filter=",".join(dids), trigger_type="scheduled", schedule_id=None, created_by=f"scheduler:{job_id}", check_items=citems, use_admin_creds=bool(job.get("use_admin_creds", 0))))
                return _finish("success" if insp.get("success") else "failed", target_count=int(insp.get("total_devices") or len(dids)), success_count=int(insp.get("success_count") or 0), failed_count=int(insp.get("failed_count") or 0), execution_id=str(insp.get("run_id") or ""), summary=str(insp.get("message") or "巡检执行已完成"))
            cmds_str, sname, is_sh = job["commands"] or "", "Scheduled Job", False
            if job["script_id"] and (sc := conn.execute("SELECT name, content, script_type FROM scripts WHERE id = ?", (job["script_id"],)).fetchone()):
                cmds_str, sname, is_sh = sc["content"], sc["name"], sc["script_type"] == "shell"
            is_sh = is_sh or cmds_str.strip().startswith("#!")
            cmds = [] if is_sh else [c.strip() for c in cmds_str.split("\n") if c.strip()]
            now_iso = datetime.now().isoformat()
            conn.execute("INSERT INTO playbook_executions (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, f"scheduled:{job_id}", job["name"], "mixed", json.dumps(dids), "{}", "running", 0, str(job.get("created_by") or "system"), 5, now_iso, now_iso))
            cleanup_expired_playbook_outputs(conn); conn.commit()
            tot_fail, tot_ok, fail_dets, rlock, svc = 0, 0, [], asyncio.Lock(), AutomationService(driver_type="netmiko")
            revoked_mid_batch: dict[str, Any] | None = None
            s_beg, s_end = "---NETOPS_BEGIN---", "---NETOPS_END---"
            def _upd_dev(drid: str, st: str, emsg: str, pdata: dict, smono: float) -> None:
                pe, pj, px, _ = protect_output(pdata)
                with _db() as c:
                    c.execute("UPDATE execution_device_results SET status = ?, error_message = ?, phases_json = ?, phases_encrypted = ?, raw_output_expires_at = ?, completed_at = ?, duration_ms = ? WHERE id = ?",
                              (st, emsg, pj, pe, px, datetime.now().isoformat(), max(0, int((time.monotonic() - smono) * 1000)), drid)); c.commit()
            async def _exec_dev(did: str):
                nonlocal tot_fail, tot_ok, revoked_mid_batch
                if revoked_mid_batch is not None:
                    async with rlock:
                        fail_dets.append(f"授权策略变更已暂停设备 {did}: {revoked_mid_batch['error_code']}")
                    return
                dev = dmap.get(did)
                if not dev:
                    async with rlock: tot_fail += 1; fail_dets.append(f"设备 {did} 不存在")
                    return
                dev_entitled, dev_ent_info = _check_dynamic_job_entitlement(job, stage="execute_device", run_id=run_id, device=dev, write=bool(job.get("is_config")))
                if not dev_entitled:
                    revoked_mid_batch = dev_ent_info
                    async with rlock:
                        fail_dets.append(f"授权策略变更已暂停设备 {did}: {dev_ent_info['error_code']}")
                    return
                d = dict(dev)
                if d.get("platform_profile_id") and not (atype == "script_run" and job.get("script_id")):
                    emsg, nerr = f"设备 {d.get('hostname') or did} 已绑定平台，计划任务必须使用 platform action_code", datetime.now().isoformat()
                    pe, pj, px, _ = protect_output({"execute": {"status": "failed", "commands": cmds, "output": emsg}})
                    with _db() as c:
                        c.execute("INSERT INTO execution_device_results (id, execution_id, device_id, hostname, ip_address, status, error_message, phases_json, phases_encrypted, raw_output_expires_at, started_at, completed_at, duration_ms) VALUES (?, ?, ?, ?, ?, 'failed', ?, ?, ?, ?, ?, ?, 0)", (str(uuid.uuid4()), run_id, did, d.get("hostname") or "", d.get("ip_address") or "", emsg, pj, pe, px, nerr, nerr)); c.commit()
                    async with rlock: tot_fail += 1; fail_dets.append(emsg)
                    return
                creds, uadm = resolve_device_credentials(d), job.get("use_admin_creds", 0) == 1
                d.update(username=creds.get("admin_username" if uadm else "normal_username") or "", password=creds.get("admin_password" if uadm else "normal_password") or "", enable_password=creds.get("enable_password") or "")
                smono, drid = time.monotonic(), str(uuid.uuid4())
                with _db() as c:
                    c.execute("INSERT INTO execution_device_results (id, execution_id, device_id, hostname, ip_address, status, started_at) VALUES (?, ?, ?, ?, ?, 'running', ?)", (drid, run_id, did, d["hostname"], d["ip_address"], datetime.now().isoformat())); c.commit()
                try:
                    loop = asyncio.get_event_loop()
                    is_srv = any(t in str(d.get("platform") or "").lower() for t in ("linux", "ubuntu", "centos", "debian", "redhat", "server")) or "server" in str(d.get("device_category") or "").lower()
                    csnap = list(cmds)
                    if is_sh and is_srv:
                        d["asset_type"] = "server"
                        raw = await loop.run_in_executor(None, lambda: svc.orchestrator.execute_single(d, "script", cmds_str))
                        so, se = str(raw.get("stdout") or raw.get("output") or "").strip(), str(raw.get("stderr") or raw.get("error") or "").strip()
                        eres = [{"success": raw.get("success", False), "output": f"{so}\n[stderr]\n{se}".strip() if se else so, "error": se}]
                    elif is_sh:
                        tmp = f"/tmp/netops_{uuid.uuid4().hex}.sh"
                        wrapped = f"echo '{base64.b64encode(cmds_str.encode()).decode()}' | base64 -d > {tmp}; printf '\\n{s_beg}\\n'; /bin/bash {tmp} > {tmp}.log 2>&1; sleep 1; cat {tmp}.log; printf '\\n{s_end}\\n'; rm -f {tmp} {tmp}.log"
                        eres = await loop.run_in_executor(None, lambda: svc.execute_commands(d, [wrapped], is_config=False))
                    else:
                        eres = await loop.run_in_executor(None, lambda: svc.execute_commands(d, csnap, is_config=bool(job.get("is_config")) and not is_srv))
                    ok, proc, anom, amsg, citer = all(r.get("success", False) for r in eres), [], False, "", (iter(csnap) if not is_sh else None)
                    for r in eres:
                        o, e = r.get("output") or r.get("stdout") or "", r.get("error") or r.get("stderr") or ""
                        out = f"{o}\n[stderr]\n{e}" if (o and e) else (f"ERROR: {e}" if e else str(o))
                        if is_sh and not is_srv and s_beg in out:
                            tail = out.split(s_beg)[-1]
                            out = tail.split(s_end)[0].strip() if s_end in tail else tail.strip() + "\n[Warning: Execution might be incomplete]"
                        lbl = next(citer, None) if citer else None
                        proc.append(f"# {' | '.join(csnap) if job.get('is_config') else lbl}\n{out}" if lbl else out)
                        for ln in out.split("\n"):
                            if "CRITICAL" in ln or "ERROR" in ln:
                                anom, amsg = True, f"检测到严重异常: {' '.join(ln.split())}"; break
                        if not anom:
                            for ln in out.split("\n"):
                                if "WARNING" in ln:
                                    amsg = f"检测到警告: {' '.join(ln.split())}"; break
                    lbl = d["hostname"] or d["ip_address"]
                    if ok and not anom:
                        pst = "success"
                        async with rlock: tot_ok += 1
                    else:
                        pst = "failed"
                        async with rlock: tot_fail += 1; fail_dets.append(f"设备 {lbl} 业务异常: {amsg}" if ok else f"设备 {lbl} 执行失败")
                    _upd_dev(drid, pst, amsg if anom else ("" if ok else "Command failure"), {"execute": {"status": pst, "commands": [sname] if is_sh else cmds, "output": "\n".join(proc).strip()}}, smono)
                except Exception as exc:
                    async with rlock: tot_fail += 1; fail_dets.append(f"设备 {d['hostname'] or d['ip_address']} 异常: {exc}")
                    _upd_dev(drid, "failed", str(exc), {"execute": {"status": "failed", "commands": [], "output": str(exc)}}, smono)
            # Execute sequentially so mid-batch license revocation halts subsequent devices deterministically.
            for did in dids:
                await _exec_dev(did)
                if revoked_mid_batch is not None:
                    break
            if revoked_mid_batch is not None:
                conn.execute("UPDATE playbook_executions SET status = ?, total_devices = ?, success_count = ?, failed_count = ?, updated_at = ? WHERE id = ?", ("paused_license", len(dids), tot_ok, tot_fail, datetime.now().isoformat(), run_id))
                _mark_dynamic_job_paused(conn, job_id, revoked_mid_batch)
                return {
                    "status": "paused",
                    "target_count": len(dids),
                    "success_count": tot_ok,
                    "failed_count": tot_fail,
                    "execution_id": run_id,
                    "error_code": revoked_mid_batch["error_code"],
                    "reason": revoked_mid_batch["reason"],
                    "policy_revision": revoked_mid_batch["policy_revision"],
                    "summary": "；".join(fail_dets[:10]) or revoked_mid_batch["message"],
                }
            fst = "success" if tot_fail == 0 else ("failed" if tot_ok == 0 else "partial")
            conn.execute("UPDATE playbook_executions SET status = ?, total_devices = ?, success_count = ?, failed_count = ?, updated_at = ? WHERE id = ?", (fst, len(dids), tot_ok, tot_fail, datetime.now().isoformat(), run_id))
            return _finish(fst, target_count=len(dids), success_count=tot_ok, failed_count=tot_fail, execution_id=run_id, summary="；".join(fail_dets[:10]))
        except Exception as exc:
            logger.exception("Scheduled job %s failed with exception", job_id)
            conn.rollback()
            return {"status": "unknown", "execution_id": run_id, "summary": str(exc)}

async def notify_job_failure(job, details, *, run_id: str, connection=None) -> str:
    from services.monitoring_notification_outbox_service import enqueue_alert_delivery
    tid, jid, nrid = str(job.get("tenant_id") or "").strip(), str(job.get("id") or "").strip(), str(run_id or "").strip()
    if not tid:
        raise ValueError("Scheduled job failure notification requires a tenant_id")
    if not jid or not nrid:
        raise ValueError("Scheduled job failure notification requires job and run IDs")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    alert = {"title": f"🔴 NetOps 异常告警: {job['name']}", "object_name": job["name"], "ip_address": "N/A", "status": "active", "severity": "major", "first_occurrence": now, "last_occurrence": now, "tenant_id": tid, "event_kind": "active", "message": f"任务名称: {job['name']}\n执行方式: 定时任务\n异常设备数: {len(details)}\n----------------------------\n详细异常详情:\n" + "\n".join(details[:10])}
    dkey = f"scheduled-job:{jid}:run:{nrid}:workspace:active"
    owns = connection is None
    conn = connection or get_db_connection()
    try:
        enqueue_alert_delivery(delivery_key=dkey, channel="workspace", payload=alert, connection=conn)
        if owns: conn.commit()
        return dkey
    except Exception:
        if owns: conn.rollback()
        raise
    finally:
        if owns: conn.close()

def sync_scheduler_jobs(scheduler):
    from apscheduler.triggers.cron import CronTrigger
    for sj in scheduler.get_jobs():
        if sj.id.startswith("dyn_"):
            scheduler.remove_job(sj.id)
    with _db() as conn:
        for job in conn.execute("SELECT id, name, job_type, action_type, cron_expr, scheduled_at, status, is_config FROM scheduled_jobs WHERE enabled = 1 AND deleted_at IS NULL").fetchall():
            jdict = dict(job)
            jid = jdict["id"]
            entitled, ent_info = _check_dynamic_job_entitlement(jdict, stage="register")
            if not entitled:
                _mark_dynamic_job_paused(conn, jid, ent_info)
                continue
            if str(jdict.get("status") or "") == "paused_license":
                if bool(jdict.get("is_config")):
                    logger.info("[SchedulerPolicy] Keeping paused write job %s inactive until re-approved", jid)
                    continue
                _mark_dynamic_job_resumed(conn, jid)
            try:
                if jdict["job_type"] == "cron" and jdict["cron_expr"]:
                    scheduler.add_job(run_scheduled_automation_job_sync_wrapper, CronTrigger.from_crontab(jdict["cron_expr"], timezone=scheduler.timezone), id=f"dyn_{jid}", args=[jid], replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=300)
                elif jdict["job_type"] == "once" and jdict["scheduled_at"]:
                    rdt = datetime.fromisoformat(jdict["scheduled_at"])
                    rdt = rdt.replace(tzinfo=scheduler.timezone) if rdt.tzinfo is None else rdt
                    if rdt > datetime.now():
                        scheduler.add_job(run_scheduled_automation_job_sync_wrapper, "date", run_date=rdt, id=f"dyn_{jid}", args=[jid], replace_existing=True)
            except Exception as exc:
                logger.error("Failed to schedule %sjob %s: %s", "one-time " if jdict["job_type"] == "once" else "", jdict["name"], exc)

def run_scheduled_automation_job_sync_wrapper(job_id: str):
    from core.scheduler_lock import acquire_scheduler_lock
    if (lease := acquire_scheduler_lock(f"dyn_{job_id}", expire_seconds=300)) is None:
        return
    loop = None
    try:
        with lease:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(run_scheduled_automation_job(job_id))
    except Exception as exc:
        logger.error("Error in scheduled job wrapper for %s: %s", job_id, exc)
    finally:
        if loop is not None:
            loop.close(); asyncio.set_event_loop(None)

def _parse_ntc(platform: str, command: str, output: str) -> list[dict]:
    try:
        from ntc_templates.parse import parse_output
        res = parse_output(platform=platform, command=command, data=output)
        return res if isinstance(res, list) else []
    except Exception as exc:
        logger.debug("NTC templates %s parse failed: %s", command, exc); return []

def parse_cisco_interfaces(output: str) -> list[dict]: return _parse_ntc("cisco_ios", "show interfaces", output)
def parse_cisco_interfaces_status(output: str) -> list[dict]: return _parse_ntc("cisco_ios", "show interfaces status", output)
def parse_huawei_interfaces(output: str) -> list[dict]: return _parse_ntc("huawei_vrp", "display interface", output)

def normalize_collected_interface_status(value: object) -> str:
    t = str(value or "").strip().lower()
    return "unknown" if not t else "down" if "down" in t else "up" if (t == "up" or " up" in t) else "unknown"

def normalize_collected_interface_rate(value: object) -> float:
    if value in (None, ""): return 0.0
    if isinstance(value, (int, float)): return float(value)
    m = re.search(r"([-+]?\d+(?:\.\d+)?)\s*(k|m|g|t)?(?:bit/s|bits/s|bit|bps)?", str(value).strip().lower().replace(",", ""))
    return float(m.group(1)) * {"k": 1e3, "m": 1e6, "g": 1e9, "t": 1e12}.get(m.group(2) or "", 1.0) if m else 0.0

def parse_cisco_ip_interface_brief(output: str) -> list[dict]:
    out = []
    for raw in str(output or "").splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(("Interface", "---", "Building", "Router")): continue
        p = ln.split()
        if len(p) >= 6 and re.match(r"^[A-Za-z][A-Za-z0-9./:-]*$", p[0]):
            out.append({"interface": p[0], "ip_address": "" if p[1].lower() in {"unassigned", "unset", "unknown"} else p[1], "admin_status": normalize_collected_interface_status(" ".join(p[4:-1])), "oper_status": normalize_collected_interface_status(p[-1])})
    return out

def parse_huawei_ip_interface_brief(output: str) -> list[dict]:
    out = []
    for raw in output.splitlines():
        ln, low = raw.strip(), raw.strip().lower()
        if not ln or low.startswith("interface") or "ip-address" in low or "---" in ln or "physical" in low: continue
        p = ln.split()
        if len(p) >= 4:
            out.append({"interface": p[0], "ip_address": "" if p[1].lower() in ("unassigned", "unset", "*") else p[1].split("/")[0], "status": "up" if "up" in p[2].lower() else "down", "protocol": "up" if "up" in p[3].lower() else "down"})
    return out

def parse_generic_ip_interface_brief(output: str) -> list[dict]:
    out = []
    for raw in str(output or "").splitlines():
        ln = raw.strip()
        if not ln or ln.lower().startswith(("interface", "---", "building", "router", "port", "name")): continue
        p = ln.split()
        if len(p) >= 2 and re.match(r"^[A-Za-z][A-Za-z0-9./:-]*$", p[0]):
            im, st = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b", ln), ("up" if "up" in ln.lower() else "down")
            out.append({"interface": p[0], "ip_address": im.group(0).split("/")[0] if im else "", "status": st, "protocol": st})
    return out

def parse_cisco_interfaces_regex(output: str) -> list[dict]:
    out = []
    for blk in re.split(r"\n(?=[a-zA-Z0-9\/\.\-\:]+\s+is\s+)", output):
        if not blk.strip() or not (m := re.match(r"^([a-zA-Z0-9\/\.\-\:]+)\s+is\s+([^,]+),\s+line\s+protocol\s+is\s+(\S+)", blk.splitlines()[0], re.I)): continue
        name, adm, opr = m.groups()
        dm, mm, mt, bw, low = re.search(r"Description:\s*(.+)$", blk, re.M | re.I), re.search(r"address\s+is\s+([0-9a-fA-F\.\-]{14})", blk, re.I), re.search(r"MTU\s+(\d+)\s+bytes", blk, re.I), re.search(r"BW\s+(\d+)\s+Kbit", blk, re.I), blk.lower()
        out.append({"interface": name, "link_status": "up" if "up" in adm.lower() else "down", "protocol_status": "up" if "up" in opr.lower() else "down", "description": dm.group(1).strip() if dm else "", "address": mm.group(1).replace(".", "").replace("-", "").lower() if mm else "", "mtu": int(mt.group(1)) if mt else 1500, "bandwidth": float(bw.group(1)) * 1000.0 if bw else 0.0, "duplex": "full" if "full-duplex" in low else ("half" if "half-duplex" in low else "auto")})
    return out

def parse_cisco_interfaces_status_regex(output: str) -> list[dict]:
    out = []
    for raw in output.splitlines():
        ln = raw.strip()
        if not ln or any(k in ln.lower() for k in ("port", "name", "status", "vlan", "duplex", "speed", "type", "---")): continue
        p = ln.split()
        if len(p) >= 4 and (vlan := next((x for x in p[1:] if x.lower() in ("trunk", "routed") or (x.isdigit() and 0 < int(x) < 4096)), None)):
            out.append({"port": p[0], "vlan": vlan})
    return out

def parse_huawei_interfaces_regex(output: str) -> list[dict]:
    out = []
    for blk in re.split(r"\n(?=[a-zA-Z0-9\/\.\-\:]+\s+current\s+state\s*:)", output):
        if not blk.strip() or not (m := re.match(r"^([a-zA-Z0-9\/\.\-\:]+)\s+current\s+state\s*:\s*(\S+)", blk.splitlines()[0], re.I)): continue
        name, state = m.groups()
        pm, dm, mm, mt, sp, low = re.search(r"Line\s+protocol\s+current\s+state\s*:\s*(\S+)", blk, re.I), re.search(r"Description:\s*(.+)$", blk, re.M | re.I), re.search(r"Hardware\s+address\s+is\s+([0-9a-fA-F\.\-]{14})", blk, re.I), re.search(r"The\s+Maximum\s+Frame\s+Length\s+is\s+(\d+)|MTU\s+(\d+)", blk, re.I), re.search(r"Speed\s*:\s*(\d+)\s*(Mb/s|Gb/s|Mbps|Gbps)", blk, re.I), blk.lower()
        out.append({"interface": name, "link_status": "up" if "up" in state.lower() else "down", "protocol_status": "up" if pm and "up" in pm.group(1).lower() else "down", "description": dm.group(1).strip() if dm else "", "address": mm.group(1).replace(".", "").replace("-", "").lower() if mm else "", "mtu": int(mt.group(1) or mt.group(2)) if mt else 1500, "bandwidth": (float(sp.group(1)) * (1e9 if "g" in sp.group(2).lower() else 1e6)) if sp else 0.0, "duplex": "full" if "full" in low else ("half" if "half" in low else "auto")})
    return out

def _interface_detail_rows_from_snmp(records: list[dict]) -> list[dict]:
    rows = []
    for r in records:
        if not (name := str(r.get("name") or r.get("interface") or "").strip()): continue
        try: sbps = float(r.get("speed_mbps") or 0) * 1_000_000
        except (TypeError, ValueError, OverflowError): sbps = 0.0
        rows.append({"interface": name, "description": str(r.get("description") or ""), "link_status": r.get("admin_status") or "unknown", "protocol_status": r.get("status") or "unknown", "address": str(r.get("mac_address") or ""), "mtu": r.get("mtu") or 1500, "bandwidth": sbps, "duplex": "auto"})
    return rows

def _build_interface_record(dev_id: str, item: dict, *, ip_addr: str | None, is_l3: bool | None, switchport_mode: str | None, access_vlan: int | None = None, preserve_switch: bool = False) -> dict:
    rate = normalize_collected_interface_rate(item.get("bandwidth", 0.0))
    return {"device_id": dev_id, "name": item["interface"], "description": item.get("description", ""), "admin_status": normalize_collected_interface_status(item.get("link_status", "down")), "oper_status": normalize_collected_interface_status(item.get("protocol_status", "down")), "primary_ip": ip_addr, "ip_address": ip_addr, "is_l3": is_l3, "mac_address": item.get("address", ""), "mtu": item.get("mtu", 1500), "speed": rate, "bandwidth": rate, "duplex": item.get("duplex", "auto"), "switchport_mode": switchport_mode, "access_vlan": access_vlan, "_preserve_switch_attrs": preserve_switch}

def _persistable_snmp_interfaces(device_id: str, records: list[dict]) -> list[dict]:
    return [_build_interface_record(device_id, it, ip_addr=None, is_l3=None, switchport_mode=None, preserve_switch=True) for it in _interface_detail_rows_from_snmp(records)]

def _collect_registry_interfaces(device: dict, *, snmp_interfaces: list[dict] | None = None) -> list[dict]:
    from services.platform_registry_service import execute_platform_action
    user = {"id": f"scheduler:{device.get('id') or 'unknown'}", "username": "scheduler-collector", "role": "Operator", "tenant_id": device.get("tenant_id") or ""}
    arecs: dict[str, list[dict]] = {}
    for code in (("get_interface_brief", "get_ip_interfaces") if snmp_interfaces else ("get_interfaces", "get_interface_brief", "get_ip_interfaces")):
        try:
            res = execute_platform_action(str(device["id"]), code, user=user)
        except Exception as exc:
            from drivers.ssh_compat import get_ssh_error_code
            ec = get_ssh_error_code(str(exc))
            logger.warning("Registry interface action failed device=%s action=%s: %s", device.get("hostname") or device.get("id"), code, ec or type(exc).__name__)
            if ec: break
            continue
        if res.get("success"):
            arecs[code] = res.get("records") or []
    merged: dict[str, dict] = {}
    def _merge(rec: dict, *, source: str) -> None:
        if not (name := str(rec.get("interface") or rec.get("local_interface") or rec.get("name") or "").strip()): return
        it = merged.setdefault(normalize_interface_name(name).lower(), {"device_id": device["id"], "name": name, "description": "", "admin_status": "unknown", "oper_status": "unknown", "primary_ip": None, "ip_address": None, "is_l3": None, "mac_address": "", "mtu": 1500, "speed": 0.0, "bandwidth": 0.0, "duplex": "auto", "switchport_mode": None if snmp_interfaces else "l3", "access_vlan": None})
        it["name"] = it.get("name") or name
        if source in {"get_interfaces", "snmp"}:
            it["description"], it["mac_address"] = str(rec.get("description") or it["description"] or ""), str(rec.get("mac_address") or it["mac_address"] or "")
            if (mtu := _to_int(rec.get("mtu"), 0)) > 0: it["mtu"] = mtu
            if (rate := normalize_collected_interface_rate(float(rec.get("speed_mbps") or 0) * 1_000_000 if source == "snmp" else rec.get("speed"))) > 0: it["speed"] = it["bandwidth"] = rate
            if source == "snmp":
                it["admin_status"], it["oper_status"] = normalize_collected_interface_status(rec.get("admin_status")), normalize_collected_interface_status(rec.get("status"))
        if source in {"get_interface_brief", "get_ip_interfaces"} and not snmp_interfaces:
            if rec.get("admin_status") not in (None, ""): it["admin_status"] = normalize_collected_interface_status(rec.get("admin_status"))
            if rec.get("oper_status") not in (None, ""): it["oper_status"] = normalize_collected_interface_status(rec.get("oper_status"))
        if mode := str(rec.get("switchport_mode") or "").strip().lower(): it["switchport_mode"] = mode
        if (rv := rec.get("access_vlan", rec.get("vlan"))) not in (None, "") and (v := _to_int(rv, -1)) >= 0: it["access_vlan"] = v
        if ip := str(rec.get("ip_address") or rec.get("ip") or "").strip():
            it["primary_ip"] = it["ip_address"] = ip; it["is_l3"], it["switchport_mode"] = True, "l3"
    for r in snmp_interfaces or []: _merge(r, source="snmp")
    for code, recs in arecs.items():
        for r in recs: _merge(r, source=code)
    for it in merged.values():
        if it["is_l3"] is None and not snmp_interfaces: it["is_l3"], it["switchport_mode"] = False, "access"
        it["_preserve_switch_attrs"] = bool(snmp_interfaces and not it.get("switchport_mode"))
    return list(merged.values())

def _batch_persist_interfaces(db_conn, all_interfaces: list[dict]) -> None:
    dedup = {(i["device_id"], n): i for i in all_interfaces if (n := normalize_interface_name(i["name"]).lower())}
    if not dedup:
        return
    dids = list({k[0] for k in dedup})
    ex_map = {(r["device_id"], normalize_interface_name(r["interface_name"]).lower()): r["id"] for r in db_conn.execute(f"SELECT id, device_id, interface_name FROM interfaces WHERE device_id IN ({','.join('?' for _ in dids)})", tuple(dids)).fetchall() if normalize_interface_name(r["interface_name"])}
    pres_r, over_r, ins_r = [], [], []
    for (did, norm), i in dedup.items():
        vals = (i["description"], i["admin_status"], i["oper_status"], i["mac_address"], _to_int(i.get("mtu"), 1500), float(i.get("speed") or 0.0), float(i.get("bandwidth") or 0.0), i["duplex"], i["switchport_mode"], i["access_vlan"], i.get("primary_ip"), i.get("ip_address"), None if i.get("is_l3") is None else bool(i.get("is_l3")))
        if eid := ex_map.get((did, norm)):
            (pres_r if i.get("_preserve_switch_attrs") else over_r).append(vals + (eid,))
        else:
            ins_r.append((f"intf-{uuid.uuid4().hex[:12]}", did, i["name"], *(v if v is not None or idx in {8, 9, 12} else "" for idx, v in enumerate(vals))))
    use_pg = hasattr(db_conn, "execute_values_batch")
    for rows, pres in ((pres_r, True), (over_r, False)):
        if not rows: continue
        if use_pg:
            execute_values_batch(db_conn, f"UPDATE interfaces AS t SET description = v.description, admin_status = v.admin_status, oper_status = v.oper_status, mac_address = COALESCE(NULLIF(v.mac_address, ''), t.mac_address), mtu = COALESCE(NULLIF(v.mtu, 0), t.mtu), speed = COALESCE(NULLIF(v.speed, 0), t.speed), bandwidth = COALESCE(NULLIF(v.bandwidth, 0), t.bandwidth), duplex = COALESCE(NULLIF(NULLIF(v.duplex, ''), 'auto'), t.duplex), switchport_mode = {'COALESCE(v.switchport_mode, t.switchport_mode)' if pres else 'v.switchport_mode'}, access_vlan = {'COALESCE(v.access_vlan, t.access_vlan)' if pres else 'v.access_vlan'}, primary_ip = COALESCE(v.primary_ip, t.primary_ip), ip_address = COALESCE(v.ip_address, t.ip_address), is_l3 = COALESCE(v.is_l3, t.is_l3) FROM (VALUES %s) AS v(description, admin_status, oper_status, mac_address, mtu, speed, bandwidth, duplex, switchport_mode, access_vlan, primary_ip, ip_address, is_l3, id) WHERE t.id = v.id", rows, template=_IFACE_UPDATE_TEMPLATE)
        else:
            sql = f"UPDATE interfaces SET description = ?, admin_status = ?, oper_status = ?, mac_address = COALESCE(NULLIF(?, ''), mac_address), mtu = COALESCE(NULLIF(?, 0), mtu), speed = COALESCE(NULLIF(?, 0), speed), bandwidth = COALESCE(NULLIF(?, 0), bandwidth), duplex = COALESCE(NULLIF(NULLIF(?, ''), 'auto'), duplex), switchport_mode = {'COALESCE(?, switchport_mode)' if pres else '?'}, access_vlan = {'COALESCE(?, access_vlan)' if pres else '?'}, primary_ip = COALESCE(?, primary_ip), ip_address = COALESCE(?, ip_address), is_l3 = COALESCE(?, is_l3) WHERE id = ?"
            for r in rows: db_conn.execute(sql, r)
    if ins_r:
        execute_values_batch(db_conn, "INSERT INTO interfaces (id, device_id, interface_name, description, admin_status, oper_status, mac_address, mtu, speed, bandwidth, duplex, interface_type, switchport_mode, access_vlan, primary_ip, ip_address, is_l3) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'physical', ?, ?, ?, ?, ?)", ins_r)

def sync_topology_and_interfaces_job(device_ids: set[str] | None = None, *, collect_interfaces: bool = True):
    allowed, ent_info = _check_catalog_task_entitlement("sync_topology_and_interfaces_job")
    if not allowed:
        logger.warning("[SchedulerPolicy] Paused sync_topology_and_interfaces_job (code=%s, policy_revision=%s)", ent_info["error_code"], ent_info["policy_revision"])
        return {"status": "paused", "error_code": ent_info["error_code"], "policy_revision": ent_info["policy_revision"], "devices_total": 0, "devices_complete": 0, "devices_failed": 0, "devices_skipped": 0, "devices_partial": 0, "device_results": []}
    with _db() as conn:
        devices = _fetch_online_devices(conn, device_ids)
    if not devices:
        return _aggregate_topology_device_results([])
    if_devs = filter_devices(devices, "interface_ip") if collect_interfaces else []
    topo_devs = filter_devices(devices, "lldp")
    topo_ids = {str(d.get("id") or "") for d in topo_devs}
    skipped_topo = [d for d in devices if str(d.get("id") or "") not in topo_ids]
    from netmiko import ConnectHandler
    from services.topology_service import PLATFORM_MAP
    def _collect_dev(dev: dict) -> list[dict]:
        try:
            from services.interface_collection_service import _collect_snmp_interfaces
            snmp_if = _collect_snmp_interfaces(dev) or []
        except Exception as exc:
            logger.info("SNMP interface collection for %s unavailable (%s); retaining CLI", dev.get("hostname") or dev.get("id"), type(exc).__name__)
            snmp_if = []
        if dev.get("platform_profile_id"):
            return _collect_registry_interfaces(dev, snmp_interfaces=snmp_if or None)
        did = dev["id"]
        from drivers.ssh_compat import is_ssh_port_open
        if not is_ssh_port_open(dev.get("ip_address"), _to_int(dev.get("management_port") or dev.get("port"), 22)):
            return _persistable_snmp_interfaces(did, snmp_if) if snmp_if else []
        from core.platform_utils import normalize_device_platform
        plat = normalize_device_platform(dev.get("vendor"), dev.get("platform"))
        nm_dev, en_pw = _build_netmiko_device(dev, plat, PLATFORM_MAP)
        is_c, is_h = "cisco" in plat, ("huawei" in plat or "h3c" in plat)
        cmds = (["show interfaces status", "show ip interface brief"] if snmp_if else ["show interfaces", "show interfaces status", "show ip interface brief"]) if is_c else (["display ip interface brief"] if snmp_if else ["display interface", "display ip interface brief"]) if is_h else (["show interfaces terse"] if snmp_if else ["show interfaces", "show interfaces terse"]) if "juniper" in plat else (["show ip interface brief"] if snmp_if else ["show interfaces", "show ip interface brief"])
        try:
            with limited_connect_handler(dev, ConnectHandler, **nm_dev) as cli:
                if en_pw:
                    try: cli.enable()
                    except Exception: pass
                outs = {c: cli.send_command(c, use_textfsm=False) for c in cmds}
                if is_c:
                    dets = _interface_detail_rows_from_snmp(snmp_if) if snmp_if else (parse_cisco_interfaces(outs.get("show interfaces", "")) or parse_cisco_interfaces_regex(outs.get("show interfaces", "")))
                    st_map = {normalize_interface_name(x.get("port")).lower(): x for x in (parse_cisco_interfaces_status(outs.get("show interfaces status", "")) or parse_cisco_interfaces_status_regex(outs.get("show interfaces status", "")))}
                    ip_b = parse_cisco_ip_interface_brief(outs.get("show ip interface brief", ""))
                elif is_h:
                    dets = _interface_detail_rows_from_snmp(snmp_if) if snmp_if else (parse_huawei_interfaces(outs.get("display interface", "")) or parse_huawei_interfaces_regex(outs.get("display interface", "")))
                    st_map, ip_b = {}, parse_huawei_ip_interface_brief(outs.get("display ip interface brief", ""))
                else:
                    dets = _interface_detail_rows_from_snmp(snmp_if) if snmp_if else parse_cisco_interfaces_regex(outs.get(cmds[0], ""))
                    st_map, ip_b = {}, parse_generic_ip_interface_brief(outs.get(cmds[-1], "") if snmp_if else (outs.get(cmds[1], "") if len(cmds) > 1 else ""))
                ip_ok, ip_map, parsed, seen = bool(ip_b), {normalize_interface_name(i.get("interface")).lower(): i for i in ip_b if i.get("interface")}, [], set()
                for it in dets:
                    if not (iname := it.get("interface")): continue
                    norm = normalize_interface_name(iname).lower(); seen.add(norm)
                    ip_a = (ip_map.get(norm) or {}).get("ip_address", "") if ip_ok else None
                    if is_c:
                        st = st_map.get(norm, {}); v = st.get("vlan")
                        mode, vlan = ("trunk", None) if (v and "trunk" in str(v).lower()) else (("access", int(v)) if (v and str(v).isdigit()) else ("access", None))
                        parsed.append(_build_interface_record(did, it, ip_addr=ip_a, is_l3=bool(ip_a) if ip_ok else None, switchport_mode=mode if (st or not snmp_if) else None, access_vlan=vlan, preserve_switch=bool(snmp_if and not st)))
                    else:
                        parsed.append(_build_interface_record(did, it, ip_addr=ip_a, is_l3=bool(ip_a) if ip_ok else None, switchport_mode=("l3" if ip_a else None) if snmp_if else ("l3" if ip_a else "access"), preserve_switch=bool(snmp_if and not ip_a)))
                if not is_c and ip_ok:
                    parsed.extend(_build_interface_record(did, {"interface": x["interface"], "link_status": x.get("status", "up"), "protocol_status": x.get("protocol", "up")}, ip_addr=x.get("ip_address", ""), is_l3=True, switchport_mode="l3") for norm, x in ip_map.items() if norm not in seen and x.get("interface"))
                return parsed
        except Exception as exc:
            logger.error("Failed to collect interfaces for device %s: %s", dev.get("hostname"), exc)
            return _persistable_snmp_interfaces(did, snmp_if) if snmp_if else []
    all_if: list[dict] = []
    if if_devs:
        with ThreadPoolExecutor(max_workers=min(5, len(if_devs))) as ex:
            for fut in as_completed([ex.submit(_collect_dev, d) for d in if_devs]):
                all_if.extend(fut.result())
    if all_if:
        with _db() as dc:
            try:
                _batch_persist_interfaces(dc, all_if); dc.commit()
                logger.info("Successfully updated %d interfaces in DB.", len(all_if))
            except Exception as err:
                logger.error("Failed to write interfaces to DB: %s", err)
    from services.topology_service import discover_lldp_neighbors, rebuild_links_from_observations
    async def _run_disc():
        return await _run_topology_discovery_batch(topo_devs, skipped_topo, discover_lldp_neighbors, rebuild_links_from_observations)
    try:
        asyncio.get_running_loop().create_task(_run_disc())
        return _pending_topology_summary(topo_devs, skipped_topo)
    except RuntimeError:
        loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
        try: return loop.run_until_complete(_run_disc())
        finally: loop.close()

def poll_endpoints_job():
    allowed, ent_info = _check_catalog_task_entitlement("poll_endpoints_job")
    if not allowed:
        logger.warning("[SchedulerPolicy] Paused poll_endpoints_job (code=%s, policy_revision=%s)", ent_info["error_code"], ent_info["policy_revision"])
        return {"status": "paused", "error_code": ent_info["error_code"], "policy_revision": ent_info["policy_revision"]}
    try:
        from services.endpoint_tracker_service import track_and_locate_endpoints
        track_and_locate_endpoints()
    except Exception as exc:
        logger.error("Failed to execute cached endpoint localization: %s", exc)

def _routing_record_value(record: dict, *names: str):
    if not isinstance(record, dict): return ""
    norm = {str(k).lower(): v for k, v in record.items()}
    return next((v for n in names if (v := norm.get(n.lower())) not in (None, "")), "")

def _bgp_route_identity(item: dict) -> tuple[str, ...]:
    return tuple("" if item.get(f) is None else str(item.get(f)) for f in ("device_id", "vrf_name", "prefix", "next_hop", "metric", "loc_pref", "weight", "as_path", "local_as", "is_best", "is_active"))

def _persist_routing_neighbor_results(db_conn, results: list[dict], last_update: str) -> dict[str, int]:
    upd_devs, del_pairs, seen_p, ins_rows = set(), [], set(), []
    for res in results:
        if not res.get("success"): continue
        did, protos = str(res.get("device_id") or "").strip(), {str(p or "").strip().lower() for p in (res.get("protocols") or []) if str(p or "").strip()}
        if not did or not protos: continue
        upd_devs.add(did)
        for p in sorted(protos):
            if (did, p) not in seen_p: seen_p.add((did, p)); del_pairs.append((did, p))
        for it in res.get("neighbors") or []:
            p = str(it.get("protocol") or "").strip().lower()
            if not p or p not in protos: continue
            nip, nid, lif = str(it.get("neighbor_ip") or "").strip(), str(it.get("neighbor_id") or "").strip(), str(it.get("local_interface") or "").strip()
            vrf = str(it.get("vrf_name") or "default").strip() or "default"
            row_id = f"{did}_{p}_{nip or nid}_{lif}" if vrf == "default" else f"{did}_{p}_{vrf}_{nip or nid}_{lif}"
            ins_rows.append((row_id, did, p, vrf, nid, nip, lif, it.get("state") or "", it.get("uptime") or "", it.get("local_as", 0), it.get("remote_as", 0), it.get("area_id") or "", last_update))
    if del_pairs: _delete_by_pairs(db_conn, "routing_neighbors", "device_id", "LOWER(protocol)", del_pairs)
    if ins_rows: execute_values_batch(db_conn, "INSERT INTO routing_neighbors (id, device_id, protocol, vrf_name, neighbor_id, neighbor_ip, local_interface, state, uptime, local_as, remote_as, area_id, last_updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ins_rows)
    db_conn.commit()
    return {"updated_devices": len(upd_devs), "updated_protocols": len(seen_p), "inserted_neighbors": len(ins_rows)}

def _normalize_snmp_neighbor_row(dev_id: str, protocol: str, record: dict) -> dict | None:
    if not isinstance(record, dict): return None
    nip = str(record.get("neighbor_ip") or record.get("peer_ip") or "").strip()
    if protocol == "bgp":
        if not nip: return None
        up = record.get("uptime_seconds")
        return {"device_id": dev_id, "protocol": "bgp", "peer_key": record.get("peer_key") or nip, "neighbor_id": str(record.get("router_id") or nip).strip(), "neighbor_ip": nip, "state": str(record.get("state") or ""), "uptime": str(up) if up is not None else "", "local_as": _to_int(record.get("local_as")), "remote_as": _to_int(record.get("remote_as")), "area_id": "", "local_interface": str(record.get("interface") or "")}
    nid = str((record.get("neighbor_system_id") or record.get("neighbor_id") or record.get("system_id") or "") if protocol == "isis" else (record.get("router_id") or record.get("neighbor_id") or nip)).strip()
    if not nid and not nip: return None
    return {"device_id": dev_id, "protocol": protocol, "neighbor_id": nid or nip, "neighbor_ip": nip or (nid if protocol != "isis" else ""), "state": str(record.get("state") or ""), "uptime": "", "local_as": _to_int(record.get("local_as")), "remote_as": _to_int(record.get("remote_as")), "area_id": str(record.get("area_id") or ("0.0.0.0" if protocol == "ospf" else "")), "local_interface": str(record.get("interface") or "")}

def _normalize_cli_neighbor_rows(dev_id: str, key: str, records: list[dict]) -> list[dict]:
    out = []
    for rec in records:
        if key == "bgp":
            if not (nip := _routing_record_value(rec, "bgp_neigh", "bgp_neighbor", "neighbor", "peer_address", "peer", "neighbor_ip", "peer_ip")): continue
            ras = next((_to_int(_routing_record_value(rec, f), -1) for f in ("neigh_as", "asn", "as", "peer_as", "remote_as", "neighbor_as") if _routing_record_value(rec, f) not in (None, "") and _to_int(_routing_record_value(rec, f), -1) >= 0), 0)
            las = next((_to_int(_routing_record_value(rec, f), -1) for f in ("local_as", "local_as_num", "local_as_number", "my_as") if _routing_record_value(rec, f) not in (None, "") and _to_int(_routing_record_value(rec, f), -1) >= 0), 0)
            sr = _routing_record_value(rec, "state_pfxrcd", "state", "pfx_rcd", "status")
            st = "Established" if (not sr or str(sr).isdigit() or str(sr).lower() in ("established", "established/established")) else str(sr)
            out.append({"device_id": dev_id, "protocol": "bgp", "neighbor_id": str(nip), "neighbor_ip": str(nip), "state": st, "uptime": str(_routing_record_value(rec, "up_down", "uptime", "elapsed_time", "time")), "local_as": las, "remote_as": ras, "area_id": "", "local_interface": ""})
        else:
            nid, nip = _routing_record_value(rec, "neighbor_id", "router_id", "system_id", "peer", "neighbor"), _routing_record_value(rec, "address", "ip_address", "neighbor_address", "neighbor_ip", "peer_ip", "peer_address", "next_hop")
            if not nid and not nip: continue
            out.append({"device_id": dev_id, "protocol": key, "neighbor_id": nid or nip, "neighbor_ip": nip or nid, "state": _routing_record_value(rec, "state", "status"), "uptime": "", "local_as": 0, "remote_as": 0, "area_id": _routing_record_value(rec, "area_id") or ("0.0.0.0" if key == "ospf" else ""), "local_interface": _routing_record_value(rec, "interface", "interface_name", "local_interface", "ifname")})
    return out

def sync_routing_neighbors_job(device_ids: set[str] | None = None, *, disabled_protocols: set[str] | None = None, explicit_protocols: set[str] | None = None):
    allowed, ent_info = _check_catalog_task_entitlement("sync_routing_neighbors_job")
    if not allowed:
        logger.warning("[SchedulerPolicy] Paused sync_routing_neighbors_job (code=%s, policy_revision=%s)", ent_info["error_code"], ent_info["policy_revision"])
        return {"status": "paused", "error_code": ent_info["error_code"], "policy_revision": ent_info["policy_revision"], "target_count": 0, "updated_devices": 0, "failed_devices": 0, "collected_protocols": []}
    with _db() as conn:
        devices = _fetch_online_devices(conn, device_ids)
        route_rows = conn.execute("SELECT DISTINCT device_id, protocol FROM route_table").fetchall() if explicit_protocols is None else []
    if not devices:
        return {"target_count": 0, "updated_devices": 0, "failed_devices": 0, "collected_protocols": []}
    rprotos: dict[str, set[str]] = {}
    for r in route_rows:
        did, canon = str(r["device_id"] or ""), _PROTOCOL_ALIASES.get(str(r["protocol"] or "").strip().lower(), str(r["protocol"] or "").strip().lower())
        if did and canon in _PROTOCOL_ORDER: rprotos.setdefault(did, set()).add(canon)
    if explicit_protocols is None:
        dis = {str(p).strip().lower() for p in (disabled_protocols or set())}
        dyn_p = tuple(p for p in _PROTOCOL_ORDER if p not in dis)
    else:
        req = {str(p).strip().lower() for p in explicit_protocols}
        if not req or (req - set(_PROTOCOL_ORDER)):
            raise ValueError("Explicit routing collector selection is invalid")
        dyn_p = tuple(p for p in _PROTOCOL_ORDER if p in req)
    l3_devs, en_cats, pol_ov = [], {}, {}
    for dev in devices:
        did = str(dev.get("id") or "")
        if explicit_protocols is not None:
            if normalize_device_role(dev.get("role")) in _L3_ROLES:
                l3_devs.append(dev); en_cats[did] = list(dyn_p); pol_ov[did] = set(dyn_p)
            continue
        if normalize_device_role(dev.get("role")) not in _L3_ROLES and not (should_collect(dev, "routes") or any(should_collect(dev, p) for p in dyn_p)):
            continue
        cats = []
        for p in dyn_p:
            en = should_collect(dev, p)
            auto = should_collect(dev, "routes") and not en and explicit_collector_override(dev, p) is not False and p in rprotos.get(did, set())
            if en or auto: cats.append(p)
            if auto: pol_ov.setdefault(did, set()).add(p)
        if cats: l3_devs.append(dev); en_cats[did] = cats
    if not l3_devs:
        return {"target_count": 0, "updated_devices": 0, "failed_devices": 0, "collected_protocols": []}
    from services.operational_data_service import collect_operational_data
    def _collect(dev: dict) -> dict:
        did, cats = str(dev.get("id") or ""), en_cats.get(str(dev.get("id") or ""), [])
        if not cats:
            return {"device_id": did, "success": False, "protocols": [], "snmp_protocols": [], "neighbors": []}
        nbrs, ok_p, ok_sp, cli_c, screds = [], set(), set(), [], {}
        try:
            from services.vault_service import resolve_collector_credentials
            screds = resolve_collector_credentials(dev).get("snmp") or {}
        except Exception: pass
        sip, sver = str(screds.get("server") or dev.get("ip_address") or "").strip(), str(screds.get("version") or "2c").strip()
        is_v3 = sver.casefold() in {"3", "v3", "snmpv3"}
        sprof, sport = (dict(screds) if is_v3 else str(screds.get("community") or "")), _to_int(screds.get("port"), 161)
        sok = bool(is_snmp_collection_enabled(dev) and screds.get("configured") and sip and (is_v3 or sprof))
        for proto in cats:
            can_s = proto in {"bgp", "ospf", "isis", "rip"}
            if proto == "eigrp":
                from core.platform_utils import normalize_device_platform
                can_s = normalize_device_platform(str(dev.get("vendor") or ""), str(dev.get("platform") or "")).startswith("cisco_")
            if not can_s or not sok:
                cli_c.append(proto); continue
            variants = ("ospf", "ospfv3") if proto == "ospf" else (proto,)
            vrecs, fv, okv = [], [], set()
            for var in variants:
                try:
                    from services.snmp_service import collect_snmp_routing_neighbors
                    recs = asyncio.run(collect_snmp_routing_neighbors(sip, sprof, var, sport, version=sver, **({"platform": str(dev.get("platform") or dev.get("vendor") or "")} if var == "bgp" else {})))
                    st = str(getattr(recs, "collection_status", "success") or "success")
                    if not isinstance(recs, list) or st not in {"success", "no_neighbors"} or (not recs and st != "no_neighbors"):
                        raise RuntimeError("incomplete SNMP neighbor result")
                    okv.add(var); vrecs.extend(recs)
                except Exception:
                    fv.append(var)
            if fv:
                cli_c.append(proto); continue
            nrows = [r for r in (_normalize_snmp_neighbor_row(did, proto, rec) for rec in vrecs) if r is not None]
            if len(nrows) != len(vrecs) or (not nrows and okv != set(variants)):
                if proto not in cli_c: cli_c.append(proto)
                continue
            ok_p.add(proto); ok_sp.add(proto); nbrs.extend(nrows)
        if "bgp" in cats:
            try:
                from services.bgp_route_stats_service import collect_device_bgp_stats_and_vpnv4_peers, persist_bgp_route_stats
                vpn_res = collect_device_bgp_stats_and_vpnv4_peers(dev)
                if vpn_res.get("stats"):
                    persist_bgp_route_stats(did, vpn_res["stats"])
                existing_bgp_keys = {(str(r.get("vrf_name") or "default"), str(r.get("neighbor_ip") or "")) for r in nbrs if r.get("protocol") == "bgp"}
                for vp in vpn_res.get("vpnv4_peers") or []:
                    vk = (str(vp.get("vrf_name") or "default"), str(vp.get("neighbor_ip") or ""))
                    if vk not in existing_bgp_keys:
                        existing_bgp_keys.add(vk)
                        nbrs.append({"device_id": did, **vp})
                        ok_p.add("bgp")
            except Exception as exc:
                logger.debug("[Scheduler Job] VPNv4 BGP peer/stats collection failed for %s: %s", did, exc)
        if cli_c:
            from drivers.ssh_compat import is_ssh_port_open
            if is_ssh_port_open(dev.get("ip_address"), _to_int(dev.get("management_port") or dev.get("port"), 22)):
                try: payload = collect_operational_data(dev, categories=cli_c, policy_override_categories=(pol_ov.get(did, set()) & set(cli_c)) or None)
                except Exception: payload = {}
                for cr in payload.get("categories", []):
                    k = str(cr.get("key") or "").strip().lower()
                    if k not in cli_c or k not in _PROTOCOL_ORDER: continue
                    recs = cr.get("records") or []
                    crows = _normalize_cli_neighbor_rows(did, k, recs)
                    if cr.get("success") and str(cr.get("parse_status") or "").strip().lower() == "matched" and recs and len(crows) == len(recs):
                        if k == "bgp" and any("*" in str(r.get("uptime") or "") for r in crows):
                            try:
                                from services.bgp_route_stats_service import resolve_overflow_bgp_uptimes
                                resolve_overflow_bgp_uptimes(dev, crows, is_vpnv4=False)
                            except Exception:
                                pass
                        ok_p.add(k); nbrs.extend(crows)
                    else:
                        ok_p.discard(k)
        return {"device_id": did, "success": bool(ok_p), "protocols": sorted(ok_p), "snmp_protocols": sorted(ok_sp), "neighbors": nbrs}
    results = []
    with ThreadPoolExecutor(max_workers=min(5, len(l3_devs))) as ex:
        fmap = {ex.submit(_collect, d): d for d in l3_devs}
        for fut in as_completed(fmap):
            try: results.append(fut.result())
            except Exception as exc:
                logger.debug("[Scheduler Job] Neighbor collection error: %s", exc)
                results.append({"device_id": str(fmap[fut].get("id") or ""), "success": False, "protocols": [], "snmp_protocols": [], "neighbors": []})
    ok_protos = sorted({str(p).strip().lower() for r in results for p in (r.get("protocols") or []) if str(p).strip()})
    summary: dict[str, Any] = {"updated_devices": 0, "updated_protocols": 0, "inserted_neighbors": 0}
    with _db() as dc:
        try:
            summary = _persist_routing_neighbor_results(dc, results, _beijing_now_iso())
            try:
                from services.topology_service import _sync_evidence_graph_from_observations
                _sync_evidence_graph_from_observations()
            except Exception:
                logger.debug("Failed to project routing neighbors into topology graph", exc_info=True)
        except Exception as err:
            logger.error("Failed to write routing neighbors to DB: %s", err)
    if set(ok_protos) & {"bgp", "ospf"}:
        by_id = {str(d.get("id") or ""): d for d in l3_devs}
        from services.background_monitor_service import _collect_protocol_neighbor_alerts
        for res in results:
            dev = by_id.get(str(res.get("device_id") or ""))
            if not dev or not res.get("success"): continue
            ap = ({str(p or "").strip().lower() for p in (res.get("snmp_protocols") or [])} & {"bgp"}) | ({"ospf"} if "ospf" in (res.get("protocols") or []) else set())
            prows: dict[str, list[dict[str, Any]]] = {p: [] for p in ap if p in {"bgp", "ospf"}}
            for r in res.get("neighbors") or []:
                if (p := str(r.get("protocol") or "").strip().lower()) in ap: prows.setdefault(p, []).append(r)
            if prows:
                try: asyncio.run(_collect_protocol_neighbor_alerts(dev, str(dev.get("ip_address") or ""), collected_snapshots=prows))
                except Exception as exc: logger.warning("Protocol alert projection failed for %s (%s)", dev.get("id"), type(exc).__name__)
    return {**summary, "target_count": len(l3_devs), "updated_devices": int(summary.get("updated_devices") or 0), "failed_devices": max(0, len(l3_devs) - sum(1 for r in results if r.get("success"))), "collected_protocols": ok_protos}

def _normalize_bgp_route_records(records: list[dict], device_id: str, vrf_name: str, local_as: int = 0) -> list[dict]:
    res = []
    for r in records:
        pfx, nh = _routing_record_value(r, "prefix", "network"), _routing_record_value(r, "next_hop", "nexthop")
        if not pfx or not nh: continue
        ap, orig = _routing_record_value(r, "as_path", "path", "attributes"), _routing_record_value(r, "origin")
        if orig and orig not in ap: ap = f"{ap} {orig}".strip() if ap else orig
        ib = _routing_record_value(r, "is_best", "best") or (1 if ">" in str(_routing_record_value(r, "path_selection", "flags", "status") or "") else 0)
        res.append({"device_id": device_id, "vrf_name": vrf_name, "prefix": pfx, "next_hop": nh, "metric": _to_int(_routing_record_value(r, "metric")), "loc_pref": _to_int(_routing_record_value(r, "loc_pref", "local_pref", "local_preference")), "weight": _to_int(_routing_record_value(r, "weight")), "as_path": ap, "local_as": local_as, "is_best": ib, "is_active": _routing_record_value(r, "is_active", "active") or ib})
    return res

def sync_bgp_routes_job(device_ids: set[str] | None = None):
    allowed, ent_info = _check_catalog_task_entitlement("sync_bgp_routes_job")
    if not allowed:
        logger.warning("[SchedulerPolicy] Paused sync_bgp_routes_job (code=%s, policy_revision=%s)", ent_info["error_code"], ent_info["policy_revision"])
        return {"status": "paused", "error_code": ent_info["error_code"], "policy_revision": ent_info["policy_revision"]}
    with _db() as conn:
        devices = _fetch_online_devices(conn, device_ids)
        bgp_dids = {str(r["device_id"]) for r in conn.execute("SELECT DISTINCT device_id FROM route_table WHERE LOWER(COALESCE(protocol, '')) IN ('b', 'bgp')").fetchall() if r["device_id"]}
        vrfs_by_dev: dict[str, set[str]] = {}
        for r in conn.execute("SELECT i.device_id, v.vrf_name FROM interfaces i JOIN vrfs v ON v.id = i.vrf_id WHERE COALESCE(v.vrf_name, '') <> '' UNION SELECT device_id, vrf_name FROM route_table WHERE COALESCE(vrf_name, '') <> '' UNION SELECT device_id, vrf_name FROM bgp_route_table WHERE COALESCE(vrf_name, '') <> '' ORDER BY device_id, vrf_name").fetchall():
            did, vrf = str(r["device_id"] or ""), str(r["vrf_name"] or "").strip()
            if did and vrf and vrf.casefold() != "default": vrfs_by_dev.setdefault(did, set()).add(vrf)
    if not devices: return
    l3_devs = [d for d in devices if (normalize_device_role(d.get("role")) in _L3_ROLES or should_collect(d, "routes") or should_collect(d, "bgp")) and (should_collect(d, "bgp") or (should_collect(d, "routes") and explicit_collector_override(d, "bgp") is not False and str(d.get("id")) in bgp_dids))]
    if not l3_devs: return
    from netmiko import ConnectHandler
    from services.operational_data_service import _build_connection_params, _parse_bgp_routes_raw, collect_operational_data
    def _collect_bgp(dev: dict) -> tuple[list[dict], set[str], set[str]]:
        did = dev["id"]
        from core.platform_utils import normalize_device_platform
        plat = normalize_device_platform(dev.get("vendor"), dev.get("platform"))
        res, ok_v, fail_v, las = [], set(), set(), 0
        try:
            ab = str(did) in bgp_dids and not should_collect(dev, "bgp")
            cats = {c.get("key"): c for c in collect_operational_data(dev, categories=["bgp", "bgp_routes"], policy_override_categories={"bgp", "bgp_routes"} if ab else None).get("categories", [])}
            if brecs := (cats.get("bgp") or {}).get("records", []):
                las = _routing_record_value(brecs[0], "local_as", "local_as_number", "local_as_num") or 0
            br = cats.get("bgp_routes") or {}; br_r = br.get("records", [])
            norm = _normalize_bgp_route_records(br_r, did, "default", las)
            if br.get("success") and str(br.get("parse_status") or "").strip().lower() == "matched" and br_r and len(norm) == len(br_r):
                res.extend(norm); ok_v.add("default")
            else: fail_v.add("default")
        except Exception: fail_v.add("default")
        dvrfs = sorted(vrfs_by_dev.get(str(did), set()))
        if dvrfs:
            if dev.get("platform_profile_id"):
                from services.platform_registry_service import execute_platform_action
                ru = {"id": f"scheduler:{did}", "username": "scheduler-collector", "role": "Operator", "tenant_id": dev.get("tenant_id") or ""}
                for vrf in dvrfs:
                    try:
                        r = execute_platform_action(str(did), "get_bgp_routes_vrf", user=ru, parameters={"vrf": vrf})
                        recs = r.get("records") or []; norm = _normalize_bgp_route_records(recs, did, vrf, las)
                        if r.get("success") and str(r.get("parse_status") or "").strip().lower() == "matched" and recs and len(norm) == len(recs):
                            res.extend(norm); ok_v.add(vrf)
                        else: fail_v.add(vrf)
                    except Exception: fail_v.add(vrf)
                return res, ok_v, fail_v
            tmpl = _VRF_BGP_CMD.get(plat, _VRF_BGP_CMD["cisco_ios"])
            try:
                cp = _build_connection_params(dev)
                with limited_connect_handler(dev, ConnectHandler, **cp) as cli:
                    if cp.get("secret"):
                        try: cli.enable()
                        except Exception: pass
                    for vrf in dvrfs:
                        try:
                            out = cli.send_command(tmpl.format(vrf=vrf), cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=30)
                            low = (out or "").strip().lower()
                            if not low or any(e in low for e in ("% invalid", "not exist", "not found", "no matching", "address family not")):
                                fail_v.add(vrf); continue
                            recs = _parse_bgp_routes_raw(out, plat); norm = _normalize_bgp_route_records(recs, did, vrf, las)
                            if not recs or len(norm) != len(recs): fail_v.add(vrf); continue
                            res.extend(norm); ok_v.add(vrf)
                        except Exception: fail_v.add(vrf)
            except Exception: fail_v.update(dvrfs)
        return res, ok_v, fail_v
    all_r, ok_dv, fail_dv = [], set(), set()
    with ThreadPoolExecutor(max_workers=min(5, len(l3_devs))) as ex:
        fmap = {ex.submit(_collect_bgp, d): d for d in l3_devs}
        for fut in as_completed(fmap):
            did = str(fmap[fut].get("id") or "")
            try:
                r, ov, fv = fut.result(); all_r.extend(r)
                if did: ok_dv.update((did, v) for v in ov); fail_dv.update((did, v) for v in fv)
            except Exception as exc:
                if did: fail_dv.add((did, "unknown"))
                logger.debug("[Scheduler Job] BGP collection error: %s", exc)
    uniq = {}
    for it in all_r: uniq.setdefault(_bgp_route_identity(it), it)
    lu = _beijing_now_iso()
    rows = [("_".join(_bgp_route_identity(i)), i["device_id"], i["vrf_name"], i["prefix"], i["next_hop"], i["metric"], i["loc_pref"], i["weight"], i["as_path"], i["local_as"], i["is_best"], i["is_active"], lu) for i in uniq.values() if (str(i.get("device_id") or ""), str(i.get("vrf_name") or "default")) in ok_dv]
    with _db() as dc:
        try:
            if ok_dv: _delete_by_pairs(dc, "bgp_route_table", "device_id", "COALESCE(vrf_name, 'default')", sorted(ok_dv))
            if rows:
                execute_values_batch(dc, "INSERT INTO bgp_route_table (id, device_id, vrf_name, prefix, next_hop, metric, loc_pref, weight, as_path, local_as, is_best, is_active, last_updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET metric = excluded.metric, loc_pref = excluded.loc_pref, weight = excluded.weight, as_path = excluded.as_path, local_as = excluded.local_as, is_best = excluded.is_best, is_active = excluded.is_active, last_updated = excluded.last_updated", rows)
            dc.commit()
            logger.info("Synced %s BGP routes across %s successful device/VRF tables (%s failed).", len(rows), len(ok_dv), len(fail_dv))
        except Exception as err:
            logger.error("Failed to write BGP routes to DB: %s", err)
