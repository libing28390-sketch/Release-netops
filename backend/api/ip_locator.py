"""IP Locator API — 根据 IP 地址实时定位设备所在交换机端口。"""
import asyncio, json, logging
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field
from core.config import settings
from core.rbac import authorize_resource, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from schemas.schemas import ConnectivityProbeRequest, IPLocateRequest, IPLocatorRunRequest, PathDiagnoseRequest
from services import ip_locator_task_service as _task_service
from services.audit_service import log_audit_event
from services.connectivity_service import run_probe_async
from services.diagnose_service import run_diagnose_async
from services.diagnosis_scope import DiagnosisScope, DiagnosisScopeError
from services.ip_locator_service import (
    get_arp_table_async, get_bgp_routes_async, get_ip_inventory_async, get_mac_changes_async,
    get_network_endpoints_async, get_route_cache_async, get_routing_neighbors_async,
    locate_mac_path_async, run_arp_sweep_async,
)
from services.ip_locator_task_service import cancel_locator_run, get_locator_run
from services.ip_locator_trace_service import add_legacy_compatibility, trace_ip_async
logger = logging.getLogger(__name__)
router = APIRouter()
_ORIG_GET_RUN, _ORIG_CANCEL_RUN = get_locator_run, cancel_locator_run
_NET_DOMAIN_ERR = {'code': 'NETWORK_DOMAIN_SCOPE_UNSUPPORTED', 'message': '当前 CMDB 尚无可核验的网络域绑定，请先按站点和 VRF 查询'}

def _resolve_task_fn(name: str, orig):
    local = globals().get(name)
    return local if local is not orig else getattr(_task_service, name)

def _owner_id(user: dict) -> str:
    return str(user.get('id') or user.get('user_id') or user.get('username') or '')

def _audit(user: dict, event_type: str, status: str, summary: str, target_type: str, target_name: str) -> None:
    log_audit_event(
        event_type=event_type, category='network', severity='info', status=status, summary=summary,
        actor_username=user.get('username'), actor_role=user.get('role'), target_type=target_type, target_name=target_name,
    )

def _authorized_locator_device_ids(user: dict, *, site_id: str = "", online_only: bool = True) -> list[str]:
    """Resolve explicit asset/site scopes to visible devices."""
    tenant_id = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and not tenant_id:
        return []
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, tenant_id, site_id, site, device_group_id FROM devices WHERE 1 = 1"
            + (" AND tenant_id = ?" if TENANT_ISOLATION_ENABLED else "")
            + (" AND status = 'online'" if online_only else "") + " ORDER BY id",
            (tenant_id,) if TENANT_ISOLATION_ENABLED else (),
        ).fetchall()
    finally:
        conn.close()
    req_site, allowed, cache = str(site_id or '').strip().lower(), [], {}
    for raw in rows:
        item = dict(raw)
        dev_site = str(item.get('site_id') or item.get('site') or '').strip()
        if req_site and dev_site.lower() != req_site:
            continue
        key = (str(item.get('tenant_id') or ''), dev_site, str(item.get('device_group_id') or ''))
        if key not in cache:
            cache[key] = authorize_resource(user, 'asset', 'read', tenant_id=key[0], site_id=key[1], device_group_id=key[2])
        if cache[key] and str(item.get('id') or ''):
            allowed.append(str(item.get('id') or ''))
    return allowed

async def _validate_run_scope(body: IPLocatorRunRequest, user: dict) -> list[str]:
    if body.network_domain_id:
        raise HTTPException(status_code=422, detail=_NET_DOMAIN_ERR)
    dev_ids = await asyncio.to_thread(_authorized_locator_device_ids, user, site_id=body.site_id)
    if not dev_ids:
        raise HTTPException(status_code=404, detail='当前授权/站点范围内没有可访问的在线网络设备')
    if body.start_device_id and body.start_device_id not in set(dev_ids):
        raise HTTPException(status_code=404, detail='指定起始设备不存在或超出当前授权范围')
    return dev_ids

def _locator_scope_hash(body: IPLocatorRunRequest, user: dict, authorized_device_ids: list[str]) -> str:
    try:
        from services.ip_locator_cache_service import IPLocatorCacheService
        return IPLocatorCacheService.scope_hash({
            'tenant_id': tenant_id_for_write(user=user), 'site_id': body.site_id, 'network_domain_id': body.network_domain_id,
            'vrf': body.vrf or 'default', 'start_device_id': body.start_device_id, 'authorized_device_ids': sorted(authorized_device_ids),
        })
    except Exception:
        return ''

def _execute_locator_run_background(run_id: str) -> None:
    from services.ip_locator_run_worker_service import run_locator_run_by_id
    run_locator_run_by_id(run_id)

async def _locator_run_is_currently_authorized(run: dict, user: dict) -> bool:
    if not isinstance(run, dict) or not isinstance(user, dict):
        return False
    run_tenant, user_tenant, site_id = str(run.get('tenant_id') or '').strip(), str(tenant_scope_for_user(user) or '').strip(), run.get('site_id')
    if (TENANT_ISOLATION_ENABLED and (not run_tenant or run_tenant != user_tenant)) or not isinstance(site_id, str):
        return False
    stats = run.get('stats')
    if isinstance(stats, str):
        try:
            stats = json.loads(stats)
        except (TypeError, ValueError):
            return False
    orig_ids = stats.get('authorized_device_ids') if isinstance(stats, dict) else None
    if not isinstance(orig_ids, list) or not orig_ids or any(not isinstance(d, str) or not d.strip() for d in orig_ids):
        return False
    try:
        cur_ids = await asyncio.to_thread(_authorized_locator_device_ids, user, site_id=site_id, online_only=False)
    except Exception as exc:
        logger.debug('[IPLocatorV2] run authorization check failed: %s', type(exc).__name__)
        return False
    if not isinstance(cur_ids, (list, tuple, set)) or any(not isinstance(d, str) or not d.strip() for d in cur_ids):
        return False
    return {d.strip() for d in orig_ids}.issubset({d.strip() for d in cur_ids})

def _scope_for_user(user: dict) -> tuple[str | None, list[str]]:
    return tenant_scope_for_user(user), _authorized_locator_device_ids(user, online_only=False)

async def _run_op_or_404(run_id: str, user: dict, *, cancel: bool = False):
    try:
        owner = _owner_id(user)
        get_fn = _resolve_task_fn('get_locator_run', _ORIG_GET_RUN)
        run = await asyncio.to_thread(get_fn, run_id, owner_id=owner)
        if run is not None and await _locator_run_is_currently_authorized(run, user):
            if cancel:
                cancel_fn = _resolve_task_fn('cancel_locator_run', _ORIG_CANCEL_RUN)
                run = await asyncio.to_thread(cancel_fn, run_id, owner_id=owner)
        else:
            run = None
    except Exception as exc:
        logger.debug('[IPLocatorV2] run %s failed: %s', 'cancel' if cancel else 'read', type(exc).__name__)
        run = None
    if run is None:
        raise HTTPException(status_code=404, detail='定位任务不存在或无权访问')
    return run

@router.post('/ip-locator/trace')
async def api_trace_ip(body: IPLocatorRunRequest, user=require_role("Viewer")):
    try:
        dev_ids = await _validate_run_scope(body, user)
        result = await trace_ip_async(
            body.ip, tenant_id=tenant_id_for_write(user=user), start_device_id=body.start_device_id,
            site_id=body.site_id, network_domain_id=body.network_domain_id, vrf=body.vrf or 'default',
            force_refresh=body.force_refresh, authorized_device_ids=dev_ids,
            route_fresh_seconds=int(getattr(settings, 'IP_LOCATOR_ROUTE_FRESH_SECONDS', 300)),
            deadline_seconds=int(getattr(settings, 'IP_LOCATOR_TASK_DEADLINE_SECONDS', 180)),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error('[IPLocatorV2] trace failed for %s: %s', body.ip, type(exc).__name__)
        raise HTTPException(status_code=500, detail='IP 定位查询失败')
    _audit(user, 'ip_locator.trace', str(result.get('status') or 'failed'),  f"IP trace: {body.ip} → {result.get('conclusion') or 'unknown'}", 'ip_address', body.ip)
    return result

class MACLocateRequest(BaseModel):
    mac: str = Field(..., min_length=12, max_length=32)
    site_id: str = Field(default='', max_length=128)

@router.post('/ip-locator/locate-mac')
async def api_locate_mac(body: MACLocateRequest, user=require_role("Viewer")):
    dev_ids = await asyncio.to_thread(_authorized_locator_device_ids, user, site_id=body.site_id, online_only=False)
    try:
        result = await locate_mac_path_async(body.mac, site_id=body.site_id, authorized_device_ids=dev_ids)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    tmac = result.get('mac_display') or body.mac
    _audit(user, 'ip_locator.locate_mac', 'success' if result.get('found') else 'not_found',
           f"MAC locate: {tmac} (locations={len(result.get('locations') or [])})", 'mac_address', tmac)
    return result

@router.get('/ip-locator/device-panorama/{device_id}')
async def api_device_holographic_panorama(
    device_id: str, highlight_port: str = Query(default='', max_length=128), q: str = Query(default='', max_length=128),
    limit: int = Query(default=50, ge=1, le=200), arp_page: int = Query(default=1, ge=1),
    arp_page_size: int = Query(default=10, ge=1, le=100), mac_page: int = Query(default=1, ge=1),
    mac_page_size: int = Query(default=10, ge=1, le=100), user=require_role("Viewer"),
):
    if device_id not in set(await asyncio.to_thread(_authorized_locator_device_ids, user, online_only=False)):
        raise HTTPException(status_code=404, detail='设备不存在或超出当前授权范围')
    from services.ipam_panorama_service import get_device_holographic_panorama
    panorama = await asyncio.to_thread(
        get_device_holographic_panorama, device_id, highlight_port=highlight_port, arp_mac_filter=q,
        limit=limit, arp_page=arp_page, arp_page_size=arp_page_size, mac_page=mac_page, mac_page_size=mac_page_size,
    )
    if panorama is None:
        raise HTTPException(status_code=404, detail='未找到设备全息信息')
    return panorama

@router.get('/ip-locator/health')
async def api_ip_locator_health(user=require_role("Viewer")):
    del user
    try:
        from services.ip_locator_cache_service import get_locator_cache
        redis_health = await get_locator_cache().ahealth_summary(probe=True)
    except Exception as exc:
        logger.debug('[IPLocatorV2] cache health unavailable: %s', type(exc).__name__)
        redis_health = {'backend': 'unknown', 'configured': False, 'available': False, 'degraded': True, 'status': 'unavailable'}
    try:
        from services.ip_locator_session_pool import get_ip_locator_session_pool
        session_pool = get_ip_locator_session_pool().snapshot()
    except Exception as exc:
        logger.debug('[IPLocatorV2] CLI session pool health unavailable: %s', type(exc).__name__)
        session_pool = {'active_sessions': 0, 'active_commands': 0,
                        'idle_timeout_seconds': int(getattr(settings, 'IP_LOCATOR_CLI_IDLE_SECONDS', 15)),
                        'max_sessions': int(getattr(settings, 'IP_LOCATOR_CLI_GLOBAL_CONCURRENCY', 5))}
    return {'feature_enabled': True, 'transport': 'ssh_cli_only', 'snmp_used': False,
            'redis': redis_health, 'ssh_session_pool': session_pool, 'timestamp': datetime.now(timezone.utc).isoformat()}

@router.post('/ip-locator/runs', status_code=202)
async def api_create_locator_run(body: IPLocatorRunRequest, background_tasks: BackgroundTasks, user=require_role("Viewer")):
    try:
        dev_ids = await _validate_run_scope(body, user)
        scope_hash = _locator_scope_hash(body, user, dev_ids)
        run = await asyncio.to_thread(
            _task_service.create_locator_run,
            owner_id=_owner_id(user), target_ip=body.ip, tenant_id=tenant_id_for_write(user=user),
            scope_hash=scope_hash, network_domain_id=body.network_domain_id, site_id=body.site_id,
            vrf_name=body.vrf or 'default', start_device_id=body.start_device_id, force_refresh=body.force_refresh,
            authorization_scope_hash=scope_hash,
            deadline_seconds=int(getattr(settings, 'IP_LOCATOR_TASK_DEADLINE_SECONDS', 180)),
            initial_stats={'authorized_device_ids': dev_ids},
        )
        background_tasks.add_task(_execute_locator_run_background, str(run.get('id') or ''))
        return run
    except HTTPException:
        raise
    except Exception as exc:
        logger.error('[IPLocatorV2] run creation failed: %s', type(exc).__name__)
        raise HTTPException(status_code=503, detail='IP 定位任务暂不可用')

@router.get('/ip-locator/runs/{run_id}')
async def api_get_locator_run(run_id: str, user=require_role("Viewer")):
    return await _run_op_or_404(run_id, user, cancel=False)

@router.post('/ip-locator/runs/{run_id}/cancel')
async def api_cancel_locator_run(run_id: str, user=require_role("Viewer")):
    return await _run_op_or_404(run_id, user, cancel=True)

@router.post('/ip-locator/locate')
async def api_locate_ip(body: IPLocateRequest, user=require_role("Viewer")):
    try:
        dev_ids = await asyncio.to_thread(_authorized_locator_device_ids, user)
        req_tenant = tenant_id_for_write(user=user)
        trace_result = await trace_ip_async(
            body.ip, tenant_id=req_tenant, force_refresh=body.force_refresh,
            enable_ping=bool(getattr(body, 'enable_ping', False)), authorized_device_ids=dev_ids,
            route_fresh_seconds=int(getattr(settings, 'IP_LOCATOR_ROUTE_FRESH_SECONDS', 300)),
            deadline_seconds=int(getattr(settings, 'IP_LOCATOR_TASK_DEADLINE_SECONDS', 180)),
        )
        result = await asyncio.to_thread(
            add_legacy_compatibility, trace_result, tenant_id=req_tenant, authorized_device_ids=dev_ids,
        )
    except Exception as exc:
        logger.error("[IPLocator] locate failed for %s: %s", body.ip, exc)
        raise HTTPException(status_code=500, detail=f'IP 定位查询失败: {exc}')
    found = bool(result.get('found'))
    _audit(user, 'ip_locator.locate', 'success' if found else 'not_found',  f"IP locate: {body.ip} → {'found' if found else 'not found'}", 'ip_address', body.ip)
    return result

@router.get('/ip-locator/arp-table')
async def api_get_arp_table(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_arp_table_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

def _arp_sweep_message(sweep: dict, total: int) -> str:
    collected, eligible = int(sweep.get('collected_entries') or 0), int(sweep.get('eligible_devices') or 0)
    total_el, backoff = int(sweep.get('total_eligible_devices') or eligible), int(sweep.get('skipped_backoff_devices') or 0)
    dev_res = sweep.get('device_results') or []
    failed = sum(1 for i in dev_res if i.get('status') == 'failed')
    no_data = sum(1 for i in dev_res if i.get('status') == 'no_data')
    if sweep.get('skipped'):
        return '已有 ARP 采集正在运行或当前无法获取采集锁，本次触发已跳过；请稍后刷新或重试。'
    if collected:
        return f'本次从 {eligible} 台设备采集到 {collected} 条 ARP 记录，当前共 {total} 条。' + (f'其中 {failed} 台失败、{no_data} 台无条目。' if (failed or no_data) else '')
    if eligible:
        note = f'；另有 {backoff} 台设备处于退避期，本轮未重试' if backoff else ''
        return f'已检查 {eligible} 台设备，但本次没有解析到新的 ARP 记录（失败 {failed} 台、无条目 {no_data} 台）{note}；当前表保留 {total} 条历史数据。'
    if total_el and backoff:
        return f'当前有 {total_el} 台设备在 ARP 采集范围内，其中 {backoff} 台因上次失败处于退避期；本轮未重新连接设备，当前表保留 {total} 条历史数据。'
    if total_el:
        return f'当前有 {total_el} 台设备在 ARP 采集范围内，但本轮没有到期设备；当前表保留 {total} 条历史数据。'
    return '当前没有配置可用于 ARP 采集的在线设备。'

@router.post('/ip-locator/arp-sweep')
async def api_trigger_arp_sweep(user=require_role("Operator")):
    try:
        tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
        sweep = await run_arp_sweep_async(device_ids=set(dev_ids)) or {}
        if not sweep.get('skipped'):
            from services.ip_locator_service import project_endpoint_evidence
            await asyncio.to_thread(project_endpoint_evidence)
        table = await get_arp_table_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)
        return {'success': True, 'message': _arp_sweep_message(sweep, table['total']), 'data': table, 'sweep': sweep}
    except Exception as exc:
        logger.error("[ARP Sweep] manual trigger failed: %s", exc)
        raise HTTPException(status_code=500, detail=f'ARP 采集失败: {exc}')

@router.post('/ip-locator/nsot-sweep')
async def api_trigger_nsot_sweep(background_tasks: BackgroundTasks, user=require_role("Operator")):
    from services.ip_locator_service import run_unified_nsot_sync
    background_tasks.add_task(run_unified_nsot_sync)
    return {'success': True, 'message': '数据采集任务已在后台启动，同步过程可能需要 1~2 分钟，请稍后刷新查看。'}

@router.get('/ip-locator/mac-changes')
async def api_get_mac_changes(limit: int = Query(default=200, ge=1, le=1000), offset: int = Query(default=0, ge=0), user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_mac_changes_async(limit, offset, authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.post('/ip-locator/probe')
async def api_connectivity_probe(body: ConnectivityProbeRequest, user=require_role("Viewer")):
    if body.source_device_id:
        allowed_ids = set(await asyncio.to_thread(_authorized_locator_device_ids, user, online_only=False))
        if str(body.source_device_id) not in allowed_ids:
            raise HTTPException(status_code=404, detail='源设备不存在或超出当前授权范围')
    try:
        result = await run_probe_async(
            target=body.target, tests=body.tests, tcp_ports=body.tcp_ports,
            source_device_id=body.source_device_id, source_interface=body.source_interface, ping_count=body.ping_count,
        )
    except Exception as exc:
        logger.error("[ConnProbe] probe failed for %s: %s", body.target, exc)
        raise HTTPException(status_code=500, detail=f'连通性探测失败: {exc}')
    _audit(user, 'connectivity.probe', 'success', f"Connectivity probe: {body.target} tests={body.tests}", 'ip_address', body.target)
    return result

@router.post('/ip-locator/diagnose')
async def api_path_diagnose(body: PathDiagnoseRequest, user=require_role("Viewer")):
    if body.protocol not in ('ICMP', 'TCP'):
        raise HTTPException(status_code=422, detail='暂不支持 UDP 路径诊断')
    tenant = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and not tenant:
        raise HTTPException(status_code=404, detail='当前授权范围内没有可访问的设备')

    def allowed(item):
        return authorize_resource(user, 'asset', 'read', tenant_id=item.get('tenant_id') or '',
                                  site_id=item.get('site_id') or item.get('site') or '',
                                  device_group_id=item.get('device_group_id') or '')

    scope = DiagnosisScope(allowed, tenant if TENANT_ISOLATION_ENABLED else None)
    try:
        result = await asyncio.wait_for(run_diagnose_async(
            source_ip=body.source_ip, target_ip=body.target_ip, port=body.port,
            protocol=body.protocol, vrf=body.vrf, src_vrf=body.src_vrf, scope=scope,
        ), timeout=120)
    except DiagnosisScopeError:
        raise HTTPException(status_code=404, detail='无法在授权范围内唯一确定诊断设备')
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail='诊断超时，未获得完整证据')
    except Exception:
        logger.exception("[PathDiagnose] diagnose failed")
        raise HTTPException(status_code=500, detail="路径诊断失败，请检查目标和管理面连通性")
    _audit(user, 'path.diagnose', 'success',  f"Path diagnose: {body.source_ip} -> {body.target_ip}:{body.port} [{body.protocol}]", 'ip_address', body.target_ip)
    return result

@router.get('/ip-locator/network-endpoints')
async def api_get_network_endpoints(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_network_endpoints_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/ip-inventory')
async def api_get_ip_inventory(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_ip_inventory_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/route-cache')
async def api_get_route_cache(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_route_cache_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/routing-neighbors')
async def api_get_routing_neighbors(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_routing_neighbors_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/bfd-sessions')
async def api_get_bfd_sessions(user=require_role("Viewer")):
    from services.ip_locator_inventory import get_bfd_sessions_async
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_bfd_sessions_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/bgp-routes')
async def api_get_bgp_routes(user=require_role("Viewer")):
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_bgp_routes_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)

@router.get('/ip-locator/bgp-route-stats')
async def api_get_bgp_route_stats(user=require_role("Viewer")):
    from services.ip_locator_inventory import get_bgp_route_stats_async
    tenant_id, dev_ids = await asyncio.to_thread(_scope_for_user, user)
    return await get_bgp_route_stats_async(authorized_device_ids=dev_ids, tenant_id=tenant_id)
