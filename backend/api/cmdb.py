"""cmdb.py — CMDB Core Inventory API (`/api/cmdb`)."""
from contextlib import contextmanager
import csv, io, json, logging, math, threading, time
from typing import Any, Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from core.rbac import require_role
from core.read_cache import REFERENCE_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
from schemas.schemas import (
    SiteCreate, SiteImportRequest, SiteUpdate, VlanBusinessBindingCreate,
    VlanBusinessBindingUpdate, VlanCreate, VlanUpdate, VrfCreate, VrfUpdate,
)
from services import cmdb_service, job_service
from services.audit_service import log_audit_event
from services.cmdb_cache_runtime import get_cmdb_query_cache
from services.cmdb_version_service import read_versions
logger = logging.getLogger(__name__)
router = APIRouter()
_CMDB_UNVERSIONED_DEPENDENCY_RESOURCES = frozenset({'interfaces', 'vlans', 'vlan_details'})
_CMDB_BUILD_SEMAPHORE = threading.BoundedSemaphore(4)
_ASSET_SECRET_FLAGS = (
    "password_set", "normal_password_set", "admin_password_set", "enable_password_set",
    "snmp_community_set", "credential_bound", "admin_credential_bound", "snmp_credential_bound",
)
_COMPACT_JOB_STATUSES = {'queued', 'running', 'failed', 'timeout'}
_CMDB_PA_SELECT_SQL = (
    "pa.id, pa.asset_type, pa.asset_tag, pa.serial_number, pa.serial_number_source, pa.vendor, pa.model, "
    "pa.hostname, pa.site_id, pa.rack, pa.rack_unit, pa.rack_id, pa.rack_position, pa.rack_mount_kind, "
    "pa.u_height, pa.planned_start_u, pa.management_ip, pa.business_ip, pa.device_role, pa.vlan, "
    "pa.uplink_switch, pa.uplink_port, pa.status, pa.lifecycle_status, pa.asset_origin, pa.purchase_date, "
    "pa.warranty_expiry, pa.department, pa.notes, pa.platform, pa.connection_method, pa.ssh_algorithm_profile, "
    "pa.snmp_port, pa.management_port, pa.device_category, pa.function, pa.zone, pa.power_watts, pa.is_managed, "
    "pa.takeover_error, pa.created_at, pa.updated_at, "
    "(COALESCE(pa.password, '') <> '') AS password_set, (COALESCE(pa.normal_password, '') <> '') AS normal_password_set, "
    "(COALESCE(pa.admin_password, '') <> '') AS admin_password_set, (COALESCE(pa.enable_password, '') <> '') AS enable_password_set, "
    "(COALESCE(pa.snmp_community, '') <> '' OR COALESCE(pa.snmp_credential_id, '') <> '') AS snmp_community_set, "
    "(COALESCE(pa.credential_id, '') <> '') AS credential_bound, (COALESCE(pa.admin_credential_id, '') <> '') AS admin_credential_bound, "
    "(COALESCE(pa.snmp_credential_id, '') <> '') AS snmp_credential_bound"
)
_SITE_EXPORT_COLUMNS = [
    ('站点编码', 'site_code'), ('站点名称', 'site_name'), ('国家', 'country'), ('省份 / 州', 'state_province'),
    ('城市', 'city'), ('区县', 'district'), ('联系人', 'contact_name'), ('联系电话', 'contact_phone'),
    ('联系邮箱', 'contact_email'), ('时区', 'timezone'), ('详细地址', 'address'), ('状态', 'status'),
    ('租户', 'tenant_id'), ('创建时间', 'created_at'), ('更新时间', 'updated_at'),
]
_VLAN_EXPORT_COLUMNS = [
    '站点', '设备名称', '设备IP', 'VLAN ID', 'VLAN描述', '网关', '网段', '接入接口', '接口描述',
    'ARP/MAC信息', '接口采集时间', 'ARP采集时间', 'MAC采集时间', '业务系统', '业务部门', '负责人',
]
_ONLINE_STATUS_SQL = cmdb_service.ONLINE_STATUS_SQL
@contextmanager
def _db_conn():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _ok(data, message: str = "") -> dict:
    return {"success": True, "data": data, "message": message}
def _deny_scope(message: str):
    raise HTTPException(status_code=403, detail={"code": "RESOURCE_SCOPE_DENIED", "message": message})
def _multi_tenancy_disabled():
    raise HTTPException(status_code=410, detail={"code": "MULTI_TENANCY_DISABLED", "message": "Tenant management is disabled in single-organization mode"})
def _invalidate_site_caches() -> None:
    invalidate_read_cache('references'); invalidate_read_cache('rack_page')
def _csv_response(filename: str, columns: list[str], rows) -> Response:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction='ignore', lineterminator='\n')
    w.writeheader(); w.writerows(rows)
    return Response(content='\ufeff' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="{filename}"'})
def _begin_cmdb_read_snapshot(conn) -> None:
    """Pin cache generation and its SQL projection to one PostgreSQL snapshot."""
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
def _cmdb_sync_auth_scope(scope) -> dict:
    return {
        "tenant_id": scope.tenant_id,
        "site_ids": sorted(scope.site_ids) if scope.site_ids is not None else None,
        "device_group_ids": sorted(scope.device_group_ids) if scope.device_group_ids is not None else None,
    }
def _find_active_cmdb_interface_job(conn, auth_scope: dict | None = None):
    rows = conn.execute("SELECT id, scope_json FROM jobs WHERE job_type = 'interface_collection' AND status IN ('queued', 'running') ORDER BY created_at DESC").fetchall()
    for candidate in rows:
        try:
            scope = json.loads(candidate["scope_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(scope, dict) and scope.get("cmdb_cli_only") is True and (auth_scope is None or scope.get("auth_scope") == auth_scope):
            return candidate
    return None
def _cmdb_cache_generation(conn, domains: tuple[str, ...]) -> dict:
    return {'cmdb': read_versions(conn, domains)}
def _cmdb_projection_meta(
    conn, generation: dict, cache_state: str, snapshot_domains: tuple[str, ...], *,
    tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None, device_group_ids: tuple[str, ...] | None = None, site_id: str = "",
) -> dict:
    domains = sorted({str(v).strip() for v in snapshot_domains if str(v).strip()})
    last_success_at: dict[str, str | None] = {}
    snapshot_at = ""
    if domains:
        scope_clauses, scope_params = [], []
        if tenant_id is not None:
            scope_clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?"); scope_params.append(tenant_id)
        if site_ids is not None or device_group_ids is not None:
            obj_preds, obj_params = [], []
            if site_ids:
                obj_preds.append(f"d.site_id IN ({','.join('?' for _ in site_ids)})"); obj_params.extend(site_ids)
            if device_group_ids:
                obj_preds.append(f"d.device_group_id IN ({','.join('?' for _ in device_group_ids)})"); obj_params.extend(device_group_ids)
            scope_clauses.append("(" + " OR ".join(obj_preds) + ")" if obj_preds else "1 = 0")
            scope_params.extend(obj_params)
        if site_id:
            dev_site = "COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''), '')"
            scope_clauses.append(f"{dev_site} = ''" if site_id == "unassigned" else f"{dev_site} = ?")
            if site_id != "unassigned":
                scope_params.append(site_id)
        scope_sql = f" AND {' AND '.join(scope_clauses)}" if scope_clauses else ""
        rows = conn.execute(
            f"SELECT domain, MAX(last_success_at) AS last_success_at, transaction_timestamp() AS snapshot_at "
            f"FROM cmdb_collection_snapshots s JOIN devices d ON d.id = s.device_id "
            f"WHERE domain IN ({','.join('?' for _ in domains)}){scope_sql} GROUP BY domain",
            (*domains, *scope_params),
        ).fetchall()
        last_success_at = {d: None for d in domains} | {str(r["domain"]): r["last_success_at"] for r in rows}
        if rows:
            raw = rows[0].get("snapshot_at") if isinstance(rows[0], dict) else (rows[0]["snapshot_at"] if "snapshot_at" in rows[0].keys() else None)
            snapshot_at = raw.isoformat() if hasattr(raw, "isoformat") else str(raw or "")
    if not snapshot_at:
        row = conn.execute("SELECT transaction_timestamp() AS snapshot_at").fetchone()
        raw = row["snapshot_at"] if row else None
        snapshot_at = raw.isoformat() if hasattr(raw, "isoformat") else str(raw or "")
    return {
        "inventory_revision": dict(generation.get("cmdb") or {}), "dependency_watermark": None,
        "snapshot_at": snapshot_at, "last_success_at": last_success_at,
        "cache_state": cache_state, "stale_domains": [],
    }
def _cache_set(resource: str, generation: dict, scope: dict, query: dict, value) -> None:
    get_cmdb_query_cache().set_json(resource, generation=generation, scope=scope, query=query, value=jsonable_encoder(value))
def _cached_cmdb_projection(resource: str, generation: dict, scope: dict, query: dict, build):
    def _build():
        with _CMDB_BUILD_SEMAPHORE:
            return build()
    if resource in _CMDB_UNVERSIONED_DEPENDENCY_RESOURCES:
        return _build(), 'bypass'
    cache = get_cmdb_query_cache()
    if cache.redis_client is None or cache.is_cooling_down:
        return _build(), 'bypass'
    if (cached := cache.get_json(resource, generation=generation, scope=scope, query=query)) is not None:
        return cached, 'hit'
    if cache.is_cooling_down:
        return _build(), 'bypass'
    lock = cache.acquire_rebuild_lock(resource, generation=generation, scope=scope, query=query, lease_seconds=30)
    if lock is None:
        deadline = time.monotonic() + 0.1
        while not cache.is_cooling_down and time.monotonic() < deadline:
            time.sleep(0.025)
            if (cached := cache.get_json(resource, generation=generation, scope=scope, query=query)) is not None:
                return cached, 'hit'
        return _build(), 'bypass'
    try:
        if (cached := cache.get_json(resource, generation=generation, scope=scope, query=query)) is not None:
            return cached, 'hit'
        if cache.is_cooling_down:
            return _build(), 'bypass'
        value = _build()
        _cache_set(resource, generation, scope, query, value)
        return value, 'miss'
    finally:
        cache.release_rebuild_lock(lock)
def _run_cached(conn, resource: str, domains: tuple[str, ...], scope: dict, query: dict, build, *, response: Response | None, meta_domains: tuple[str, ...] | None = None, meta_kwargs: dict | None = None, on_hit=None, begin_snapshot: bool = True):
    if begin_snapshot:
        _begin_cmdb_read_snapshot(conn)
    generation = _cmdb_cache_generation(conn, domains)
    data, cache_state = _cached_cmdb_projection(resource, generation, scope, query, build)
    if cache_state == 'hit' and on_hit:
        data = on_hit(conn, data)
    if isinstance(data, dict):
        if meta_domains is not None:
            data['meta'] = _cmdb_projection_meta(conn, generation, cache_state, meta_domains, **(meta_kwargs or {}))
        elif isinstance(data.get('meta'), dict):
            data['meta']['cache_state'] = cache_state
    if response is not None:
        response.headers['X-CMDB-Cache'] = cache_state
    return _ok(data)
def _refresh_interface_profiles(conn, data):
    rows = data.get('items') if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return data
    ids = sorted({str(r.get('id') or '') for r in rows if r.get('id') and not str(r.get('id')).startswith('ipinv-')})
    if not ids:
        return data
    by_id = {str(r['id']): r for r in conn.execute(
        f"SELECT id, interface_role, utilization_warn_pct, utilization_high_pct, utilization_critical_pct FROM interfaces WHERE id IN ({','.join('?' for _ in ids)})", tuple(ids)
    ).fetchall()}
    for item in rows:
        if (cur := by_id.get(str(item.get('id') or ''))):
            for k in ('interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct'):
                item[k] = cur[k]
    return data
class InterfaceMonitoringProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interface_role: str | None = Field(default=None, min_length=1, max_length=32)
    utilization_warn_pct: float | None = Field(default=None, ge=0, le=100)
    utilization_high_pct: float | None = Field(default=None, ge=0, le=100)
    utilization_critical_pct: float | None = Field(default=None, ge=0, le=100)
    @field_validator("interface_role")
    @classmethod
    def normalize_role(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized not in cmdb_service.INTERFACE_ROLES:
            raise ValueError("interface_role must be one of: " + ", ".join(sorted(cmdb_service.INTERFACE_ROLES)))
        return normalized
    @field_validator("utilization_warn_pct", "utilization_high_pct", "utilization_critical_pct")
    @classmethod
    def require_finite_percentage(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("utilization thresholds must be finite numbers")
        return value
def _attach_asset_tags(conn, items: list[dict]) -> None:
    device_ids = [str(i.get("device_id") or "") for i in items if i.get("device_id")]
    tag_map: dict[str, list[dict]] = {}
    if device_ids:
        for row in conn.execute(
            f"SELECT dt.resource_id AS device_id, td.id, td.category, td.code, td.code AS value, td.label, "
            f"td.label_zh, td.color, td.icon, td.description, td.sort_order, td.built_in, td.created_at, td.source_type, td.is_system "
            f"FROM tag_assignments dt JOIN tag_definitions td ON td.id = dt.tag_id "
            f"WHERE dt.resource_type='device' AND dt.resource_id IN ({','.join('?' for _ in device_ids)}) "
            f"ORDER BY td.category, td.sort_order, td.code", device_ids,
        ).fetchall():
            tag = dict(row); tag_map.setdefault(str(tag.pop("device_id")), []).append(tag)
    for item in items:
        item["tags"] = tag_map.get(str(item.get("device_id") or ""), [])
def _asset_scope_kwargs(conn, user) -> dict[str, Any]:
    from services.rack_scope_service import allowed_resource_scope
    scope = allowed_resource_scope(conn, user, "asset", "view") if isinstance(user, dict) else None
    return {"tenant_id": scope.tenant_id if scope else None, "site_ids": scope.site_ids if scope else None, "device_group_ids": scope.device_group_ids if scope else None}
def _cmdb_asset_scope_clauses(conn, user, *, action: str = "view", asset_alias: str = "pa") -> tuple[list[str], list[object], object]:
    from services.rack_scope_service import RackScope, allowed_resource_scope
    if not isinstance(user, dict):
        return [], [], RackScope()
    scope = allowed_resource_scope(conn, user, "asset", action)
    clauses, params, obj_preds, obj_params = [], [], [], []
    if scope.site_ids:
        obj_preds.append(f"{asset_alias}.site_id IN ({','.join('?' for _ in scope.site_ids)})"); obj_params.extend(scope.site_ids)
    if scope.device_group_ids:
        obj_preds.append(f"EXISTS (SELECT 1 FROM devices cmdb_scope_dev WHERE cmdb_scope_dev.asset_id = {asset_alias}.id AND cmdb_scope_dev.device_group_id IN ({','.join('?' for _ in scope.device_group_ids)}))"); obj_params.extend(scope.device_group_ids)
    if scope.site_ids is not None or scope.device_group_ids is not None:
        if not obj_preds:
            return ["1 = 0"], [], scope
        clauses.append("(" + " OR ".join(obj_preds) + ")"); params.extend(obj_params)
    if scope.tenant_id:
        clauses.append(f"EXISTS (SELECT 1 FROM sites cmdb_scope_site WHERE cmdb_scope_site.id = {asset_alias}.site_id AND cmdb_scope_site.tenant_id = ?)"); params.append(scope.tenant_id)
    return clauses, params, scope
def _audit(user, event_type, severity, summary, target_type, target_id=None, target_name=None):
    try:
        log_audit_event(
            event_type=event_type, category="configuration", severity=severity, status="success", summary=summary,
            actor_username=user.get("username") if isinstance(user, dict) else None,
            actor_role=user.get("role") if isinstance(user, dict) else None,
            target_type=target_type, target_id=target_id, target_name=target_name,
        )
    except Exception:
        logger.debug("audit log failed", exc_info=True)
def _cmdb_interface_resource_scope(conn, user, action: str) -> tuple[str | None, tuple[str, ...] | None, tuple[str, ...] | None]:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from services.rack_scope_service import allowed_resource_scope
    scope = allowed_resource_scope(conn, user, "asset", action)
    if scope.site_ids == () and not scope.device_group_ids:
        _deny_scope("Insufficient permission for the interface scope")
    return scope.tenant_id, scope.site_ids, scope.device_group_ids

def _resolve_cmdb_filter_scope(
    conn, user, *, action: str = "view", requested_tenant_id: str = "", requested_site_id: str = "",
) -> tuple[str, tuple[str, ...] | None, str]:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from services.rack_scope_service import allowed_resource_scope
    scope = allowed_resource_scope(conn, user, "asset", action)
    req_tenant = str(requested_tenant_id or "").strip()
    req_site = str(requested_site_id or "").strip()
    if scope.tenant_id:
        if req_tenant and req_tenant != scope.tenant_id:
            _deny_scope("Requested tenant is outside your scope")
        effective_tenant = scope.tenant_id
    else:
        effective_tenant = req_tenant
    effective_site_ids: tuple[str, ...] | None = scope.site_ids
    effective_site = req_site
    if scope.site_ids is not None:
        if req_site:
            if req_site == "unassigned" or req_site not in scope.site_ids:
                _deny_scope("Requested site is outside your scope")
            effective_site_ids = (req_site,)
        elif not scope.site_ids and scope.device_group_ids:
            # Resolve sites containing devices in the caller's authorized groups.
            rows = conn.execute(
                f"SELECT DISTINCT COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS sid "
                f"FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
                f"WHERE d.device_group_id IN ({','.join('?' for _ in scope.device_group_ids)})",
                tuple(scope.device_group_ids),
            ).fetchall()
            effective_site_ids = tuple(sorted({str(r["sid"] or "").strip() for r in rows if str(r["sid"] or "").strip()}))
    return effective_tenant, effective_site_ids, effective_site

def _enforce_cmdb_site_scope(conn, user, site_id: str, action: str, *, allow_empty: bool = False) -> None:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from core.rbac import enforce_resource_scope
    sid = str(site_id or "").strip()
    if not sid:
        if allow_empty:
            enforce_resource_scope(user, "asset", action, conn=conn)
            return
        raise HTTPException(status_code=404, detail="Site not found")
    row = conn.execute("SELECT id, tenant_id FROM sites WHERE id = ?", (sid,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Site not found")
    enforce_resource_scope(user, "asset", action, conn=conn, tenant_id=row["tenant_id"], site_id=sid)

def _enforce_cmdb_vrf_scope(conn, user, vrf_id: str, action: str) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from core.rbac import enforce_resource_scope
    row = conn.execute("SELECT * FROM vrfs WHERE id = ?", (str(vrf_id or "").strip(),)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="VRF not found")
    rec = dict(row)
    enforce_resource_scope(user, "asset", action, conn=conn, tenant_id=rec.get("tenant_id"))
    return rec

def _enforce_cmdb_vlan_scope(conn, user, vlan_pk: str, action: str) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from core.rbac import enforce_resource_scope
    pk = str(vlan_pk or "").strip()
    if pk.startswith("cmdb-vlan-observed:"):
        try:
            stoken, _ = pk.removeprefix("cmdb-vlan-observed:").rsplit(":", 1)
            vlan_site = "" if stoken == "unassigned" else stoken
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="VLAN not found") from exc
        tenant_id = None
        if vlan_site:
            srow = conn.execute("SELECT tenant_id FROM sites WHERE id = ?", (vlan_site,)).fetchone()
            tenant_id = srow["tenant_id"] if srow else None
        enforce_resource_scope(user, "asset", action, conn=conn, tenant_id=tenant_id, site_id=vlan_site or None)
        return {"id": pk, "site_id": vlan_site, "tenant_id": tenant_id}
    row = conn.execute("SELECT * FROM vlans WHERE id = ?", (pk,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="VLAN not found")
    rec = dict(row)
    enforce_resource_scope(user, "asset", action, conn=conn, tenant_id=rec.get("tenant_id"), site_id=rec.get("site_id") or None)
    return rec

def _enforce_cmdb_binding_scope(conn, user, binding_id: str, action: str) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from core.rbac import enforce_resource_scope
    row = conn.execute(
        "SELECT b.*, s.tenant_id AS site_tenant_id FROM vlan_business_bindings b "
        "LEFT JOIN sites s ON s.id = NULLIF(b.site_id, '') WHERE b.id = ?",
        (str(binding_id or "").strip(),),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="VLAN business binding not found")
    rec = dict(row)
    enforce_resource_scope(user, "asset", action, conn=conn, tenant_id=rec.get("site_tenant_id"), site_id=rec.get("site_id") or None)
    return rec
def _enforce_cmdb_device_scope(conn, user, device_id: str, action: str) -> None:
    row = conn.execute(
        "SELECT d.id AS device_id, d.asset_id, d.device_group_id, "
        "COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id, "
        "COALESCE(NULLIF(s.id, ''), NULLIF(d.site_id, ''), '') AS site_id "
        "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
        "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
        (str(device_id or '').strip(),),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    from services.rack_scope_service import enforce_loaded_resource
    enforce_loaded_resource(user, dict(row), "asset", action)
def _enforce_cmdb_interface_job_scope(conn, user, job: dict) -> None:
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    from core.rbac import is_global_administrator
    from services.rack_scope_service import allowed_resource_scope
    if is_global_administrator(user):
        return
    deny_msg = "Insufficient permission for this interface collection job"
    viewer_scope = allowed_resource_scope(conn, user, "asset", "view")
    if viewer_scope.site_ids == () and not viewer_scope.device_group_ids:
        _deny_scope(deny_msg)
    try:
        parsed_scope = json.loads(job.get("scope_json") or "{}")
    except (TypeError, ValueError):
        parsed_scope = {}
    auth_scope = parsed_scope.get("auth_scope") if isinstance(parsed_scope, dict) else None
    if isinstance(auth_scope, dict):
        if viewer_scope.tenant_id and auth_scope.get("tenant_id") != viewer_scope.tenant_id:
            _deny_scope(deny_msg)
        for viewer_vals, job_key in ((viewer_scope.site_ids, "site_ids"), (viewer_scope.device_group_ids, "device_group_ids")):
            if viewer_vals is not None and ((jv := auth_scope.get(job_key)) is None or not set(jv).issubset(set(viewer_vals))):
                _deny_scope(deny_msg)
    scope_clauses, scope_params = cmdb_service._build_device_asset_scope_sql(
        tenant_id=viewer_scope.tenant_id, site_ids=viewer_scope.site_ids, device_group_ids=viewer_scope.device_group_ids,
        site_expr="COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(jt.site_id, ''))",
    )
    if scope_clauses:
        total_targets = int((conn.execute("SELECT COUNT(*) FROM job_targets WHERE job_id = ?", (job["id"],)).fetchone() or [0])[0] or 0)
        if total_targets == 0 and not isinstance(auth_scope, dict):
            _deny_scope(deny_msg)
        vis_row = conn.execute(
            f"SELECT COUNT(*) FROM job_targets jt LEFT JOIN devices d ON jt.target_type = 'device' AND d.id = jt.target_id "
            f"LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
            f"LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(jt.site_id, '')) "
            f"WHERE jt.job_id = ? AND {' AND '.join(scope_clauses)}",
            (job["id"], *scope_params),
        ).fetchone()
        if int((vis_row or [0])[0] or 0) != total_targets:
            _deny_scope(deny_msg)
def _crud_write(fn, *, status_code: int = 400):
    with _db_conn() as conn:
        try:
            return fn(conn)
        except ValueError as exc:
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
def _crud_mut(user, fn, *, event: str, severity: str, summary: str, target_type: str, target_id_fn=None, target_name_fn=None, summary_fn=None, msg: str = "", invalidate_sites: bool = False):
    def _op(conn):
        res = fn(conn)
        _audit(user, event, severity, summary_fn(res) if summary_fn else summary, target_type, target_id_fn(res) if target_id_fn else None, target_name_fn(res) if target_name_fn else None)
        if invalidate_sites:
            _invalidate_site_caches()
        return _ok(res, msg)
    return _crud_write(_op)
def _query_sync_targets(conn, where_sql: str, params: tuple, *, filter_online: bool) -> list[dict]:
    from services.interface_collection_service import is_online_network_device_for_interface_collection
    rows = conn.execute(
        f"SELECT d.id, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id, d.vendor, d.status, "
        f"COALESCE(NULLIF(pa.asset_type, ''), 'network_device') AS canonical_asset_type, "
        f"COALESCE(NULLIF(d.device_category, ''), NULLIF(pa.device_category, ''), '') AS canonical_device_category, "
        f"COALESCE(NULLIF(d.platform, ''), NULLIF(pa.platform, ''), '') AS canonical_platform, "
        f"COALESCE(NULLIF(d.role, ''), NULLIF(pa.device_role, ''), '') AS canonical_role "
        f"FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
        f"LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE {where_sql} ORDER BY d.hostname, d.ip_address",
        params,
    ).fetchall()
    return [
        {"target_id": dev["id"], "target_type": "device", "site_id": dev["site_id"], "vendor": dev["vendor"]}
        for row in rows
        if not filter_online or is_online_network_device_for_interface_collection(dev := dict(row))
    ] if filter_online else [{"target_id": r["id"], "target_type": "device", "site_id": r["site_id"], "vendor": r["vendor"]} for r in rows]
def _create_interface_sync_job(targets: list[dict], *, task_name: str, created_by: str, scope_extra: dict) -> dict:
    from services.network_access_lease_service import CMDB_SSH_GLOBAL_CAPACITY
    return job_service.create_job(
        job_type="interface_collection", task_name=task_name, created_by=created_by,
        targets=targets, steps=["collect_interface_status"], concurrency_limit=CMDB_SSH_GLOBAL_CAPACITY,
        retry_limit=0, timeout_seconds=180,
        scope={"collector": "cmdb_cli_snapshot_v1", "cmdb_cli_only": True, "site_concurrency": 6, "vendor_concurrency": 10, **scope_extra},
    )
def _site_payload(body, user, *, create: bool) -> dict:
    payload = body.model_dump() if create else body.model_dump(exclude_unset=True)
    if create:
        payload['tenant_id'] = tenant_id_for_write(requested=payload.get('tenant_id'), user=user)
    else:
        payload.pop('tenant_id', None)
    return payload
# ─── Assets & Resources ─────────────────────────────────
@router.get("/cmdb/assets/tree")
def api_cmdb_asset_tree(_user=require_role("Viewer")):
    with _db_conn() as conn:
        sc, sp, _ = _cmdb_asset_scope_clauses(conn, _user, action="view", asset_alias="pa")
        rows = conn.execute(
            f"SELECT COALESCE(NULLIF(pa.site_id, ''), 'unassigned') AS site_id, "
            f"COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), 'Unassigned site') AS site_name, "
            f"COALESCE(NULLIF(s.site_code, ''), '') AS site_code, COALESCE(NULLIF(pa.asset_type, ''), 'other') AS asset_type, "
            f"COALESCE(NULLIF(pa.device_category, ''), 'other') AS device_category, COALESCE(NULLIF(pa.device_role, ''), 'unassigned') AS device_role, "
            f"{_ONLINE_STATUS_SQL} AS online_status, COUNT(*) AS asset_count "
            f"FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id LEFT JOIN devices d ON d.asset_id = pa.id "
            f"{'WHERE ' + ' AND '.join(sc) if sc else ''} "
            f"GROUP BY pa.site_id, s.site_name, s.site_code, pa.asset_type, pa.device_category, pa.device_role, {_ONLINE_STATUS_SQL} "
            f"ORDER BY site_name, asset_type, device_category, device_role, online_status",
            tuple(sp),
        ).fetchall()
        return _ok({"items": [dict(r) for r in rows]})
@router.get("/cmdb/assets")
def api_cmdb_assets(
    site_id: str = "", asset_type: str = "all", device_category: str = "", device_role: str = "",
    status: str = "all", tag_ids: str = "", tag_match_all: bool = True, q: str = "",
    search_field: str = "all", search_mode: str = "fuzzy", vendor: str = "", platform: str = "",
    lifecycle_status: str = "all", include_counts: bool = False,
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=1000), _user=require_role("Viewer"),
):
    with _db_conn() as conn:
        conditions, params, _ = _cmdb_asset_scope_clauses(conn, _user, action="view", asset_alias="pa")
        for col, val, skip in (("pa.asset_type", asset_type, "all"), ("pa.device_category", device_category, ""), (_ONLINE_STATUS_SQL, status, "all")):
            if val and val != skip:
                conditions.append(f"{col} = ?"); params.append(val)
        if site_id:
            if site_id == "unassigned":
                conditions.append("COALESCE(NULLIF(TRIM(pa.site_id), ''), 'unassigned') = 'unassigned'")
            else:
                conditions.append("pa.site_id = ?"); params.append(site_id)
        if device_role:
            if device_role == "unassigned":
                conditions.append("COALESCE(NULLIF(TRIM(pa.device_role), ''), 'unassigned') = 'unassigned'")
            else:
                conditions.append("pa.device_role = ?"); params.append(device_role)
        req_tags = [v.strip() for v in tag_ids.split(",") if v.strip()][:100]
        if req_tags:
            exists = ["EXISTS (SELECT 1 FROM tag_assignments dt_filter WHERE dt_filter.resource_type='device' AND dt_filter.resource_id = d.id AND dt_filter.tag_id = ?)"] * len(req_tags)
            conditions.append(f"({(' AND ' if tag_match_all else ' OR ').join(exists)})"); params.extend(req_tags)
        for field, value in (("vendor", vendor.strip()), ("platform", platform.strip())):
            if value:
                conditions.append(f"LOWER(pa.{field}) = LOWER(?)")
                params.append(value)
        if lifecycle_status and lifecycle_status != 'all':
            conditions.append("pa.lifecycle_status = ?")
            params.append(lifecycle_status)
        if q := q.strip():
            fields = ("hostname", "asset_tag", "serial_number", "vendor", "model", "management_ip", "business_ip", "platform")
            targets = ("management_ip", "business_ip") if search_field == "ip" else ((search_field,) if search_field in fields else fields)
            exact = search_mode == "exact"
            predicate = "LOWER(pa.{}) = LOWER(?)" if exact else "pa.{} ILIKE ?"
            conditions.append("(" + " OR ".join(predicate.format(field) for field in targets) + ")")
            params.extend([q if exact else f"%{q}%"] * len(targets))
        where, offset = (f" WHERE {' AND '.join(conditions)}" if conditions else ""), (page - 1) * page_size
        rows = conn.execute(
            f"SELECT {_CMDB_PA_SELECT_SQL}, d.id AS device_id, s.site_code, s.site_name, {_ONLINE_STATUS_SQL} AS online_status, "
            f"COALESCE(NULLIF(pa.normal_username, ''), d.normal_username, '') AS normal_username, "
            f"COALESCE(NULLIF(pa.admin_username, ''), d.admin_username, '') AS admin_username, "
            f"COALESCE(NULLIF(pa.username, ''), d.username, '') AS username, COUNT(*) OVER() AS _total_count "
            f"FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id LEFT JOIN devices d ON d.asset_id = pa.id "
            f"{where} ORDER BY pa.updated_at DESC, pa.created_at DESC, pa.id, d.id LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()
        total = int(rows[0]["_total_count"] or 0) if rows else (int(conn.execute(f"SELECT COUNT(*) FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id{where}", params).fetchone()[0] or 0) if offset > 0 else 0)
        items = []
        for row in rows:
            item = dict(row); item.pop("_total_count", None)
            for flag in _ASSET_SECRET_FLAGS:
                item[flag] = bool(item.get(flag))
            items.append(item)
        if include_counts:
            ids = [item["device_id"] for item in items if item.get("device_id")]
            interfaces = cmdb_service._distinct_interface_counts(conn, device_ids=ids)
            links = cmdb_service.device_link_counts(conn, ids)
            for item in items:
                item.update(interface_count=interfaces.get(item["device_id"], 0), link_count=links.get(item["device_id"], 0))
        _attach_asset_tags(conn, items)
        return _ok({"items": items, "total": total, "page": page, "page_size": page_size, "total_pages": max(1, -(-total // page_size))})
@router.get("/cmdb/resources")
def api_cmdb_resources(
    q: str = "", search_field: str = "all", search_mode: str = "fuzzy", site_id: str = "",
    asset_type: str = "all", device_category: str = "", device_role: str = "", vendor: str = "", platform: str = "",
    status: str = "all", lifecycle_status: str = "all", tag_ids: str = "", tag_match_all: bool = True,
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=1000), _user=require_role("Viewer"),
):
    with _db_conn() as conn:
        result = cmdb_service.list_resource_search(
            conn, q=q, search_field=search_field, search_mode=search_mode, site_id=site_id,
            asset_type=asset_type, device_category=device_category, device_role=device_role, vendor=vendor, platform=platform,
            status=status, lifecycle_status=lifecycle_status,
            tag_ids=[v.strip() for v in tag_ids.replace('，', ',').replace(';', ',').split(',') if v.strip()],
            tag_match_all=tag_match_all, page=page, page_size=page_size, **_asset_scope_kwargs(conn, _user),
        )
        _attach_asset_tags(conn, result['items'])
        return _ok(result)
# ─── Network CMDB Skeleton ──────────────────────────────
@router.get("/cmdb/devices")
def api_list_cmdb_devices(_user=require_role("Viewer")):
    with _db_conn() as conn:
        return _ok(cmdb_service.list_cmdb_devices(conn, **_asset_scope_kwargs(conn, _user)))
@router.get("/cmdb/interfaces")
def api_list_cmdb_interfaces(
    has_ip: Optional[bool] = Query(default=None, description="Optionally filter by whether an interface has an assigned IP"),
    device_id: Optional[str] = Query(default=None), search: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
    response: Response = None, user=require_role("Viewer"),
):
    with _db_conn() as conn:
        _begin_cmdb_read_snapshot(conn)
        tenant_id, site_ids, device_group_ids = _cmdb_interface_resource_scope(conn, user, "view")
        return _run_cached(
            conn, 'interfaces', ('interfaces',),
            {
                'role': str(user.get('role') or ''),
                'tenant_id': tenant_id,
                'site_ids': sorted(site_ids) if site_ids is not None else None,
                'device_group_ids': sorted(device_group_ids) if device_group_ids is not None else None,
            },
            {'has_ip': has_ip, 'device_id': device_id or '', 'search': (search or '').strip(), 'page': page, 'page_size': page_size},
            lambda: cmdb_service.list_cmdb_interfaces(conn, has_ip=has_ip, device_id=device_id, search=search, page=page, page_size=page_size, tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids),
            response=response, meta_domains=("interface_inventory",), meta_kwargs={'tenant_id': tenant_id, 'site_ids': site_ids, 'device_group_ids': device_group_ids}, on_hit=_refresh_interface_profiles, begin_snapshot=False,
        )
@router.patch("/cmdb/interfaces/{interface_id}/monitoring-profile")
def api_update_cmdb_interface_monitoring_profile(interface_id: str, body: InterfaceMonitoringProfileUpdate, user=require_role("Operator")):
    def _op(conn):
        tenant_id, site_ids, device_group_ids = _cmdb_interface_resource_scope(conn, user, "update")
        return cmdb_service.update_interface_monitoring_profile(conn, interface_id, tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids, **body.model_dump(exclude_unset=True))
    return _crud_mut(user, _op, event="interface.monitoring_profile.update", severity="info", summary=f"Updated monitoring profile for interface {interface_id}", target_type="interface", target_id_fn=lambda _: interface_id, target_name_fn=lambda p: p.get("interface_name"), msg="Interface monitoring profile updated")
@router.post("/cmdb/devices/{device_id}/interfaces/snmp-refresh")
def api_refresh_device_interfaces_snmp(device_id: str, user=require_role("Operator")):
    from services.interface_collection_service import InterfaceInventorySyncError, refresh_snmp_interface_status
    with _db_conn() as conn:
        _enforce_cmdb_device_scope(conn, user, device_id, "update")
    try:
        result = refresh_snmp_interface_status(device_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="设备不存在") from exc
    except InterfaceInventorySyncError as exc:
        raise HTTPException(status_code=409 if exc.code in {"snmp_not_configured", "device_ip_missing", "snmp_collection_disabled"} else 502, detail=str(exc)) from exc
    try:
        log_audit_event(
            event_type="CMDB_INTERFACE_SNMP_REFRESH", category="cmdb", severity="info", status="success",
            summary=f"SNMP 刷新接口表：{result.get('hostname')}（{result.get('interface_count')} 个接口，{result.get('mac_count')} 个含 MAC）",
            actor_id=str(user.get("id") or "") or None, actor_username=user.get("username"), actor_role=user.get("role"),
            target_type="device", target_id=device_id, target_name=str(result.get("hostname") or device_id), device_id=device_id,
            details={k: result.get(k) for k in ("interface_count", "updated_count", "mac_count", "mac_complete", "skipped_interfaces")},
        )
    except Exception:
        logger.debug("Unable to audit SNMP interface refresh for %s", device_id, exc_info=True)
    return {"success": True, "data": result}
class CmdbInterfaceSyncRequest(BaseModel):
    device_ids: list[str] = Field(default_factory=list, max_length=200)
def run_scheduled_cmdb_interface_cli_sync() -> dict[str, Any]:
    from services.job_worker import run_job
    with _db_conn() as conn:
        active = conn.execute("SELECT id FROM jobs WHERE job_type = 'interface_collection' AND status IN ('queued', 'running') ORDER BY created_at DESC LIMIT 1").fetchone()
        if active:
            return {"skipped": True, "reason": "active_job_running", "job_id": active["id"]}
        targets = _query_sync_targets(conn, "d.status = 'online'", (), filter_online=True)
    if not targets:
        return {"skipped": True, "reason": "no_online_network_devices"}
    job = _create_interface_sync_job(targets, task_name="CMDB接口状态定时采集", created_by="system-scheduler", scope_extra={"scheduled": True, "auth_scope": {"tenant_id": None, "site_ids": None, "device_group_ids": None}})
    import asyncio
    def _vrf():
        try:
            from services.cmdb_vrf_sync_service import sync_vrfs_from_devices
            sync_vrfs_from_devices(device_ids={t["target_id"] for t in targets})
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop(); loop.create_task(run_job(job["id"])); loop.create_task(asyncio.to_thread(_vrf))
    except RuntimeError:
        asyncio.run(run_job(job["id"])); _vrf()
    return {"started": True, "job_id": job["id"], "target_count": len(targets)}
@router.post("/cmdb/interfaces/sync", status_code=202)
def api_trigger_cmdb_interface_sync(background_tasks: BackgroundTasks, body: CmdbInterfaceSyncRequest | None = None, user=require_role("Operator")):
    from services.rack_scope_service import allowed_resource_scope
    requested_ids = list(dict.fromkeys(str(i).strip() for i in ((body.device_ids if body else []) or []) if str(i).strip()))
    with _db_conn() as conn:
        scope = allowed_resource_scope(conn, user, "asset", "update")
        if scope.site_ids == () and not scope.device_group_ids:
            _deny_scope("Insufficient permission for interface collection scope")
        caller_auth_scope = _cmdb_sync_auth_scope(scope)
        if not requested_ids and (active := _find_active_cmdb_interface_job(conn, caller_auth_scope)):
            return _ok({"job_id": active['id'], "job": job_service.get_job(active['id'], conn=conn, target_statuses=_COMPACT_JOB_STATUSES, target_limit=100), "reused": True}, "接口采集任务正在执行中")
        sc, sp = cmdb_service._build_device_asset_scope_sql(tenant_id=scope.tenant_id, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids)
        where_clauses, query_params = [*sc], list(sp)
        if requested_ids:
            where_clauses.append(f"d.id IN ({', '.join('?' for _ in requested_ids)})"); query_params.extend(requested_ids)
        else:
            where_clauses.insert(0, "d.status = 'online'")
        targets = _query_sync_targets(conn, " AND ".join(where_clauses) if where_clauses else "1=1", tuple(query_params), filter_online=not requested_ids)
    if not targets:
        raise HTTPException(status_code=409, detail="未找到可采集接口的目标设备" if requested_ids else "当前没有在线网络设备可采集接口状态")
    from services.job_worker import run_job
    from services.cmdb_vrf_sync_service import sync_vrfs_from_devices
    job = _create_interface_sync_job(
        targets, task_name="CMDB单台接口采集" if len(targets) == 1 else "CMDB接口状态采集", created_by=user.get("username", "system"),
        scope_extra={"auth_scope": caller_auth_scope, **({"device_ids": requested_ids} if requested_ids else {}), "initiated_by_user_id": str(user.get("id") or user.get("user_id") or "").strip()},
    )
    background_tasks.add_task(run_job, job['id'])
    background_tasks.add_task(sync_vrfs_from_devices, tenant_id=tenant_id_for_write(requested='', user=user), device_ids={t['target_id'] for t in targets})
    return _ok({"started": True, "job_id": job['id'], "collector": "cmdb_cli_snapshot_v1", "job": job_service.get_job(job['id'], target_statuses=_COMPACT_JOB_STATUSES, target_limit=100)}, "接口状态采集任务已启动")
@router.get("/cmdb/interfaces/sync/{job_id}")
def api_get_cmdb_interface_sync(job_id: str, _user=require_role("Viewer")):
    with _db_conn() as conn:
        try:
            job = job_service.get_job(job_id, conn=conn, target_statuses=_COMPACT_JOB_STATUSES, target_limit=100)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if job.get('job_type') != 'interface_collection':
            raise HTTPException(status_code=404, detail="接口采集任务不存在")
        _enforce_cmdb_interface_job_scope(conn, _user, job)
        return _ok(job)
@router.get("/cmdb/data-quality/field-authority")
def api_cmdb_field_authority_quality(_user=require_role("Viewer")):
    with _db_conn() as conn:
        return _ok(cmdb_service.get_field_authority_quality(conn))
@router.post("/cmdb/data-quality/backfill-authority")
def api_cmdb_backfill_field_authority(user=require_role("Administrator")):
    with _db_conn() as conn:
        res = cmdb_service.backfill_field_authority(conn)
        _audit(user, "cmdb.authority.backfill", "warning", "Backfilled deterministic CMDB authority references", "cmdb_data_quality", target_name="field-authority")
        return _ok(res, "Authority references backfilled")
# ─── Tenants ────────────────────────────────────────────
@router.get("/cmdb/tenants")
def api_list_tenants(_user=require_role("Viewer")):
    with _db_conn() as conn:
        return _ok(cmdb_service.list_tenants(conn))
@router.post("/cmdb/tenants", status_code=410)
def api_create_tenant(_user=require_role("Administrator")): _multi_tenancy_disabled()
@router.put("/cmdb/tenants/{tenant_id}")
def api_update_tenant(tenant_id: str, _user=require_role("Administrator")): _multi_tenancy_disabled()
@router.delete("/cmdb/tenants/{tenant_id}")
def api_delete_tenant(tenant_id: str, _user=require_role("Administrator")): _multi_tenancy_disabled()
# ─── Sites ──────────────────────────────────────────────
@router.get("/cmdb/sites")
def api_list_sites(tenant_id: str = Query('', description="Filter by tenant"), q: str = Query('', description="Search site code or name"), page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100), _user=require_role("Viewer")):
    with _db_conn() as conn:
        if page is not None:
            eff_tenant, eff_site_ids, _ = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id)
            return _ok(cmdb_service.list_sites(conn, tenant_id=eff_tenant, q=q, page=page, page_size=page_size, site_ids=eff_site_ids))
        _begin_cmdb_read_snapshot(conn)
        eff_tenant, eff_site_ids, _ = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id)
        scope_key = json.dumps({'tenant_id': eff_tenant, 'site_ids': sorted(eff_site_ids) if eff_site_ids is not None else None}, separators=(',', ':'))
        ck = f'sites:{scope_key}:{q}:{page}:{page_size}:revision:{read_versions(conn, ("sites",)).get("sites", 0)}'
        hit, cached = read_cache.get('references', ck)
        if hit:
            return cached
        resp = _ok(cmdb_service.list_sites(conn, tenant_id=eff_tenant, q=q, site_ids=eff_site_ids))
        read_cache.set('references', ck, resp, REFERENCE_CACHE_TTL_SECONDS)
        return resp
@router.get("/cmdb/sites/export")
def api_export_sites(tenant_id: str = Query('', description="Filter by tenant"), q: str = Query('', description="Search site code or name"), _user=require_role("Viewer")):
    with _db_conn() as conn:
        eff_tenant, eff_site_ids, _ = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id)
        rows = cmdb_service.list_sites(conn, tenant_id=eff_tenant, q=q, site_ids=eff_site_ids)
        return _csv_response("sites_export.csv", [col for col, _ in _SITE_EXPORT_COLUMNS], ({col: row.get(field) or '' for col, field in _SITE_EXPORT_COLUMNS} for row in rows))
@router.post("/cmdb/sites/import")
def api_import_sites(body: SiteImportRequest, user=require_role("Operator")):
    from database import _USE_PG
    imported, errors, prepared, seen_names, tenant_keys = [], [], [], set(), set()
    with _db_conn() as conn:
        for row_number, row in enumerate(body.rows, start=2):
            payload = row.model_dump()
            tk = tenant_id_for_write(requested=payload.get('tenant_id'), user=user)
            payload['tenant_id'] = tk; tenant_keys.add(tk)
            key = (tk, str(payload.get('site_name') or '').strip().casefold())
            if key in seen_names:
                errors.append({'row': row_number, 'message': '站点名称在导入文件中重复'}); continue
            seen_names.add(key); prepared.append((row_number, payload))
        if _USE_PG:
            for tk in sorted(tenant_keys):
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (f"cmdb_site_import:{tk}",))
        if prepared:
            tl, nl = sorted(tenant_keys), sorted({str(p.get('site_name') or '').strip().casefold() for _, p in prepared})
            existing = {(str(r[0] or ''), str(r[1] or '')) for r in conn.execute(f"SELECT tenant_id, LOWER(TRIM(site_name)) FROM sites WHERE tenant_id IN ({','.join('?' for _ in tl)}) AND LOWER(TRIM(site_name)) IN ({','.join('?' for _ in nl)})", (*tl, *nl)).fetchall()}
            for row_number, payload in prepared:
                if (payload['tenant_id'], str(payload.get('site_name') or '').strip().casefold()) in existing:
                    errors.append({'row': row_number, 'message': f"站点名称已存在：{payload.get('site_name')}"})
        if errors:
            conn.rollback(); return _ok({'imported': 0, 'failed': len(errors), 'errors': errors, 'items': []}, 'Site import preflight failed')
        for row_number, payload in prepared:
            try:
                imported.append(cmdb_service.create_site(conn, commit=False, **payload))
            except ValueError as exc:
                conn.rollback(); return _ok({'imported': 0, 'failed': 1, 'errors': [{'row': row_number, 'message': str(exc)}], 'items': []}, 'Site import rolled back due to row error')
            except Exception:
                conn.rollback(); raise
        conn.commit()
        if imported:
            _audit(user, "site.import", "info", f"Imported {len(imported)} site(s)", "site", None); _invalidate_site_caches()
        return _ok({'imported': len(imported), 'failed': 0, 'errors': [], 'items': imported}, 'Site import processed')
@router.get("/cmdb/sites/{site_id}")
def api_get_site(site_id: str, _user=require_role("Viewer")):
    def _op(conn):
        _enforce_cmdb_site_scope(conn, _user, site_id, "view")
        return _ok(cmdb_service.get_site(conn, site_id))
    return _crud_write(_op, status_code=404)
@router.post("/cmdb/sites", status_code=201)
def api_create_site(body: SiteCreate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=True)
    return _crud_mut(user, lambda conn: cmdb_service.create_site(conn, **payload), event="site.create", severity="info", summary="", summary_fn=lambda s: f"Created site '{s.get('site_code')}'", target_type="site", target_id_fn=lambda s: s.get("id"), target_name_fn=lambda s: s.get("site_code"), msg="Site created", invalidate_sites=True)
@router.put("/cmdb/sites/{site_id}")
def api_update_site(site_id: str, body: SiteUpdate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=False)
    def _op(conn):
        _enforce_cmdb_site_scope(conn, user, site_id, "update")
        return cmdb_service.update_site(conn, site_id, **payload)
    return _crud_mut(user, _op, event="site.update", severity="info", summary=f"Updated site {site_id}", target_type="site", target_id_fn=lambda _: site_id, msg="Site updated", invalidate_sites=True)
@router.delete("/cmdb/sites/{site_id}")
def api_delete_site(site_id: str, replacement_site_id: str = Query('', description="Move references to this site before deletion"), user=require_role("Administrator")):
    def _op(conn):
        _enforce_cmdb_site_scope(conn, user, site_id, "delete")
        if replacement_site_id and replacement_site_id.strip():
            _enforce_cmdb_site_scope(conn, user, replacement_site_id.strip(), "update")
        return cmdb_service.delete_site(conn, site_id, replacement_site_id=replacement_site_id)
    return _crud_mut(user, _op, event="site.delete", severity="warning", summary=f"Deleted site {site_id}", target_type="site", target_id_fn=lambda _: site_id, msg="Site deleted", invalidate_sites=True)
# ─── VRFs ───────────────────────────────────────────────
@router.get("/cmdb/vrfs")
def api_list_vrfs(tenant_id: str = Query('', description="Filter by tenant"), q: str = Query('', description="Search VRF, RD or description"), page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100), _user=require_role("Viewer")):
    with _db_conn() as conn:
        eff_tenant, _, _ = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id)
        return _ok(cmdb_service.list_vrfs(conn, tenant_id=eff_tenant, q=q, page=page, page_size=page_size))
@router.post("/cmdb/vrfs/sync")
async def api_sync_vrfs(user=require_role("Operator")):
    import asyncio
    from services.cmdb_vrf_sync_service import sync_vrfs_from_devices
    result = await asyncio.to_thread(sync_vrfs_from_devices, tenant_id=tenant_id_for_write(requested='', user=user))
    _audit(user, "vrf.sync", "info", f"Auto-discovered VRFs: created={result.get('created', 0)}, updated={result.get('updated', 0)}", "vrf")
    return _ok(result, "VRF sync completed")
@router.post("/cmdb/vrfs", status_code=201)
def api_create_vrf(body: VrfCreate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=True)
    return _crud_mut(user, lambda conn: cmdb_service.create_vrf(conn, **payload), event="vrf.create", severity="info", summary=f"Created VRF '{body.vrf_name}'", target_type="vrf", target_id_fn=lambda v: v.get("id"), target_name_fn=lambda _: body.vrf_name, msg="VRF created")
@router.put("/cmdb/vrfs/{vrf_id}")
def api_update_vrf(vrf_id: str, body: VrfUpdate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=False)
    def _op(conn):
        _enforce_cmdb_vrf_scope(conn, user, vrf_id, "update")
        return cmdb_service.update_vrf(conn, vrf_id, **payload)
    return _crud_mut(user, _op, event="vrf.update", severity="info", summary=f"Updated VRF {vrf_id}", target_type="vrf", target_id_fn=lambda _: vrf_id, msg="VRF updated")
@router.delete("/cmdb/vrfs/{vrf_id}")
def api_delete_vrf(vrf_id: str, user=require_role("Administrator")):
    def _op(conn):
        _enforce_cmdb_vrf_scope(conn, user, vrf_id, "delete")
        return cmdb_service.delete_vrf(conn, vrf_id)
    return _crud_mut(user, _op, event="vrf.delete", severity="warning", summary=f"Deleted VRF {vrf_id}", target_type="vrf", target_id_fn=lambda _: vrf_id, msg="VRF deleted")
# ─── VLANs ──────────────────────────────────────────────
@router.get("/cmdb/vlans")
def api_list_vlans(
    site_id: str = Query('', description="Filter by site"), tenant_id: str = Query('', description="Filter by tenant"),
    q: str = Query('', max_length=128, description="Search VLAN, prefix, gateway, device or business"),
    status: str = Query('all', description="Filter by status"), asset_type: str = Query('', description="Filter by asset type"),
    device_category: str = Query('', description="Filter by device category"), device_role: str = Query('', description="Filter by device role"),
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    include_details: bool = Query(False, description="Include full VLAN evidence for explicit export consumers"),
    response: Response = None, _user=require_role("Viewer"),
):
    with _db_conn() as conn:
        _begin_cmdb_read_snapshot(conn)
        eff_tenant, eff_site_ids, eff_site = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id, requested_site_id=site_id)
        return _run_cached(
            conn, 'vlans', ('vlans', 'bindings', 'interfaces'),
            {'role': str(_user.get('role') or ''), 'tenant_id': eff_tenant, 'site_ids': sorted(eff_site_ids) if eff_site_ids is not None else None},
            {'site_id': eff_site, 'tenant_id': eff_tenant, 'q': q.strip(), 'status': status, 'asset_type': asset_type, 'device_category': device_category, 'device_role': device_role, 'page': page, 'page_size': page_size, 'include_details': include_details},
            lambda: cmdb_service.list_vlans(conn, site_id=eff_site, tenant_id=eff_tenant, site_ids=eff_site_ids, q=q, status=status, asset_type=asset_type, device_category=device_category, device_role=device_role, page=page, page_size=page_size, include_details=include_details, device_scoped=True),
            response=response, meta_domains=("vlan_inventory",), meta_kwargs={'tenant_id': eff_tenant or None, 'site_ids': eff_site_ids, 'site_id': eff_site}, begin_snapshot=False,
        )
@router.get("/cmdb/vlans/{vlan_pk}/details")
def api_get_vlan_details(vlan_pk: str, site_id: str = Query('', max_length=128), device_id: str = Query('', max_length=128), response: Response = None, user=require_role("Viewer")):
    def _op(conn):
        _begin_cmdb_read_snapshot(conn)
        eff_tenant, eff_site_ids, eff_site = _resolve_cmdb_filter_scope(conn, user, action="view", requested_site_id=site_id)
        _enforce_cmdb_vlan_scope(conn, user, vlan_pk, "view")
        if device_id and device_id.strip():
            _enforce_cmdb_device_scope(conn, user, device_id.strip(), "view")
        return _run_cached(
            conn, 'vlan_details', ('vlans', 'bindings', 'interfaces'),
            {'role': str(user.get('role') or ''), 'tenant_id': eff_tenant, 'site_ids': sorted(eff_site_ids) if eff_site_ids is not None else None},
            {'vlan_pk': vlan_pk, 'site_id': eff_site, 'device_id': device_id},
            lambda: cmdb_service.get_vlan_details(conn, vlan_pk, site_id=eff_site, device_id=device_id), response=response, begin_snapshot=False,
        )
    return _crud_write(_op, status_code=404)
@router.post("/cmdb/vlans", status_code=201)
def api_create_vlan(body: VlanCreate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=True)
    def _op(conn):
        _enforce_cmdb_site_scope(conn, user, payload.get("site_id") or "", "update", allow_empty=True)
        return cmdb_service.create_vlan(conn, **payload)
    return _crud_mut(user, _op, event="vlan.create", severity="info", summary=f"Created VLAN {body.vlan_id}", target_type="vlan", target_id_fn=lambda v: v.get("id"), target_name_fn=lambda _: body.name, msg="VLAN created")
@router.put("/cmdb/vlans/{vlan_pk}")
def api_update_vlan(vlan_pk: str, body: VlanUpdate, user=require_role("Operator")):
    payload = _site_payload(body, user, create=False)
    def _op(conn):
        _enforce_cmdb_vlan_scope(conn, user, vlan_pk, "update")
        if "site_id" in payload and payload["site_id"]:
            _enforce_cmdb_site_scope(conn, user, payload["site_id"], "update")
        return cmdb_service.update_vlan(conn, vlan_pk, **payload)
    return _crud_mut(user, _op, event="vlan.update", severity="info", summary=f"Updated VLAN {vlan_pk}", target_type="vlan", target_id_fn=lambda _: vlan_pk, msg="VLAN updated")
@router.delete("/cmdb/vlans/{vlan_pk}")
def api_delete_vlan(vlan_pk: str, user=require_role("Administrator")):
    def _op(conn):
        _enforce_cmdb_vlan_scope(conn, user, vlan_pk, "delete")
        return cmdb_service.delete_vlan(conn, vlan_pk)
    return _crud_mut(user, _op, event="vlan.delete", severity="warning", summary=f"Deleted VLAN {vlan_pk}", target_type="vlan", target_id_fn=lambda _: vlan_pk, msg="VLAN deleted")
@router.get("/cmdb/vlans/export")
def api_export_vlans(site_id: str = Query('', description="Filter by site"), tenant_id: str = Query('', description="Filter by tenant"), _user=require_role("Viewer")):
    with _db_conn() as conn:
        eff_tenant, eff_site_ids, eff_site = _resolve_cmdb_filter_scope(conn, _user, action="view", requested_tenant_id=tenant_id, requested_site_id=site_id)
        return _csv_response("vlan_inventory.csv", _VLAN_EXPORT_COLUMNS, cmdb_service.export_vlans(conn, site_id=eff_site, tenant_id=eff_tenant, site_ids=eff_site_ids))
# ─── VLAN Business Bindings ─────────────────────────────
@router.get("/cmdb/vlan-business-bindings")
def api_list_vlan_business_bindings(
    site_id: str = Query(''), vrf_id: str = Query(''), vlan_id: Optional[int] = Query(None, ge=1, le=4094),
    q: str = Query('', max_length=100), status: str = Query('', max_length=16),
    page: Optional[int] = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    response: Response = None, user=require_role("Viewer"),
):
    if status and status not in {'active', 'planned', 'retired'}:
        raise HTTPException(status_code=422, detail="status must be active, planned, retired, or empty")
    with _db_conn() as conn:
        _begin_cmdb_read_snapshot(conn)
        eff_tenant, eff_site_ids, eff_site = _resolve_cmdb_filter_scope(conn, user, action="view", requested_site_id=site_id)
        return _run_cached(
            conn, 'bindings', ('bindings',),
            {'role': str(user.get('role') or ''), 'tenant_id': eff_tenant, 'site_ids': sorted(eff_site_ids) if eff_site_ids is not None else None},
            {'site_id': eff_site, 'vrf_id': vrf_id, 'vlan_id': vlan_id, 'q': q.strip(), 'status': status, 'page': page, 'page_size': page_size},
            lambda: cmdb_service.list_vlan_business_bindings(conn, site_id=eff_site, vrf_id=vrf_id, vlan_id=vlan_id, q=q, status=status, tenant_id=eff_tenant or None, site_ids=eff_site_ids, page=page, page_size=page_size),
            response=response, meta_domains=(), begin_snapshot=False,
        )
@router.post("/cmdb/vlan-business-bindings", status_code=201)
def api_create_vlan_business_binding(body: VlanBusinessBindingCreate, user=require_role("Operator")):
    payload = body.model_dump()
    def _op(conn):
        _enforce_cmdb_site_scope(conn, user, payload.get("site_id") or "", "update", allow_empty=True)
        return cmdb_service.create_vlan_business_binding(conn, **payload)
    return _crud_mut(user, _op, event="vlan_business_binding.create", severity="info", summary=f"Created VLAN business binding for VLAN {body.vlan_id}", target_type="vlan_business_binding", target_id_fn=lambda d: d.get("id"), target_name_fn=lambda _: body.business_system, msg="VLAN business binding created")
@router.put("/cmdb/vlan-business-bindings/{binding_id}")
def api_update_vlan_business_binding(binding_id: str, body: VlanBusinessBindingUpdate, user=require_role("Operator")):
    payload = body.model_dump(exclude_unset=True)
    def _op(conn):
        _enforce_cmdb_binding_scope(conn, user, binding_id, "update")
        if "site_id" in payload and payload["site_id"]:
            _enforce_cmdb_site_scope(conn, user, payload["site_id"], "update")
        return cmdb_service.update_vlan_business_binding(conn, binding_id, **payload)
    return _crud_mut(user, _op, event="vlan_business_binding.update", severity="info", summary=f"Updated VLAN business binding {binding_id}", target_type="vlan_business_binding", target_id_fn=lambda _: binding_id, msg="VLAN business binding updated")
@router.delete("/cmdb/vlan-business-bindings/{binding_id}")
def api_delete_vlan_business_binding(binding_id: str, user=require_role("Administrator")):
    def _op(conn):
        _enforce_cmdb_binding_scope(conn, user, binding_id, "delete")
        return cmdb_service.delete_vlan_business_binding(conn, binding_id)
    return _crud_mut(user, _op, event="vlan_business_binding.delete", severity="warning", summary=f"Deleted VLAN business binding {binding_id}", target_type="vlan_business_binding", target_id_fn=lambda _: binding_id, msg="VLAN business binding deleted")
