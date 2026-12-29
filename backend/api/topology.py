import json
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Body, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from api.users import validate_session_token
from core.rbac import require_role
from core.read_cache import TOPOLOGY_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from core.tenant_policy import DEFAULT_TENANT_ID, TENANT_ISOLATION_ENABLED, tenant_id_for_write
from database import get_db_connection
from services import rack_scope_service
from services.device_classification_service import is_server_device
from services.topology_graph_service import (
    apply_layout_override,
    apply_relation_override,
    build_graph,
    get_edge_evidence,
    get_graph,
    get_physical_links,
    get_physical_links_with_truncation,
    get_topology_history,
    persist_graph,
    record_manual_layout_override,
    record_manual_relation_override,
)
from services.topology_impact_service import analyze_topology_impact
from services.topology_path_service import verify_topology_path
from services.topology_service import (
    acquire_topology_discovery_lease,
    create_discovery_run,
    decorate_topology_link_evidence,
    ensure_evidence_graph_synced,
    execute_discovery_run,
    find_discovery_run_by_idempotency_key,
    get_current_links,
    get_discovery_evidence,
    get_discovery_run,
    get_topology_collection_status,
    get_topology_generation_status,
    get_topology_links_aux_bundle,
    get_topology_node_metadata,
    get_topology_site_summaries,
    get_unmanaged_neighbors,
    list_discovery_runs,
    request_cancel_discovery_run,
    select_topology_discovery_devices,
)
router = APIRouter(dependencies=[require_role("Viewer")])

class TopologyDiscoveryRequest(BaseModel):
    scope: str = Field(default='full', pattern='^(full|site|devices)$')
    site_id: str = ''
    device_ids: list[str] = Field(default_factory=list, max_length=500)


class TopologyImpactAnalysisRequest(BaseModel):
    target_node_id: str | None = Field(default=None, max_length=256)
    target_device_id: str | None = Field(default=None, max_length=256)
    target_edge_id: str | None = Field(default=None, max_length=256)
    target_edge_ids: list[str] | None = Field(default=None, max_length=50)
    site_id: str | None = Field(default=None, max_length=128)
    tenant_id: str | None = Field(default=None, max_length=128)
    include_stale: bool = Field(default=False)
    page: int = Field(default=1, ge=1, le=1000)
    page_size: int = Field(default=50, ge=1, le=200)
    timeout_ms: int = Field(default=900, ge=100, le=5000)


class TopologyPathVerifyRequest(BaseModel):
    source: str = Field(..., min_length=1, max_length=256)
    destination: str = Field(..., min_length=1, max_length=256)
    vrf: str | None = Field(default=None, max_length=128)
    address_family: str = Field(default='auto', pattern='^(auto|ipv4|ipv6)$')
    time_window_minutes: int | None = Field(default=None, ge=1, le=525600)
    site_id: str | None = Field(default=None, max_length=128)
    tenant_id: str | None = Field(default=None, max_length=128)
    max_hops: int = Field(default=16, ge=1, le=32)


def _resolve_live_license_status(conn=None):
    from core.license import get_license_status, get_live_policy_revision
    try:
        live_rev = int(get_live_policy_revision(conn))
    except Exception:
        return None
    try:
        status = get_license_status(force_refresh=False)
        if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
        if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
            return None
        return status
    except Exception:
        return None


def _require_topology_license(conn=None):
    status = _resolve_live_license_status(conn)
    if status is None or not status.has_module('topology'):
        raise HTTPException(
            status_code=403,
            detail={'code': 'topology_license_denied', 'message': 'Topology module is not licensed.'},
        )
    return status


def _is_alerts_entitled(status) -> bool:
    if status is None:
        return False
    has_mod = getattr(status, 'has_module', None)
    if not callable(has_mod):
        return False
    return bool(has_mod('monitoring') or has_mod('alerts'))
_SCOPE_ERROR_MESSAGES = {
    'topology_scope_invalid': 'Topology discovery scope must be full, site, or devices.',
    'topology_site_required': 'site_id is required when scope is site.',
    'topology_device_ids_required': 'device_ids is required when scope is devices.',
    'topology_full_scope_has_selectors': 'Full discovery scope cannot include site_id or device_ids.',
    'topology_site_scope_has_device_ids': 'Site discovery scope cannot include device_ids.',
    'topology_device_scope_has_site_id': 'Device discovery scope cannot include site_id.',
    'topology_site_not_found': 'The requested topology site does not exist.',
}

def _get_authenticated_session(request: Request) -> dict:
    auth = request.headers.get('Authorization', '')
    token = auth.replace('Bearer ', '') if auth.startswith('Bearer ') else ''
    sess = validate_session_token(token)
    if not sess:
        raise HTTPException(status_code=401, detail='Not authenticated')
    return sess

def _session_from_user_or_request(user, request: Request) -> dict:
    return user if isinstance(user, dict) else _get_authenticated_session(request)

def _resolve_graph_tenant(session: dict, requested_tenant: object = None) -> str:
    session_tenant = str(session.get('tenant_id') or 'tenant-default').strip() or 'tenant-default'
    if not TENANT_ISOLATION_ENABLED:
        return str(requested_tenant or '').strip() or DEFAULT_TENANT_ID
    requested = str(requested_tenant or session_tenant).strip() or session_tenant
    if str(session.get('role') or '').lower() == 'administrator':
        return requested
    if requested != session_tenant:
        raise HTTPException(status_code=403, detail='Topology tenant access denied')
    return session_tenant

def _topology_asset_scope(conn, user):
    if not isinstance(user, dict):
        return None
    return rack_scope_service.allowed_resource_scope(conn, user, 'asset', 'view')

def _authorized_topology_device_ids(conn, scope) -> list[str] | None:
    if scope is None or (scope.site_ids is None and scope.device_group_ids is None and not scope.tenant_id):
        return None
    if (scope.site_ids is not None or scope.device_group_ids is not None) and not scope.site_ids and not scope.device_group_ids:
        return []
    clauses: list[str] = []
    params: list = []
    if scope.site_ids is not None or scope.device_group_ids is not None:
        scope_or: list[str] = []
        if scope.site_ids:
            scope_or.append('s.id = ANY(?)')
            params.append(list(scope.site_ids))
        if scope.device_group_ids:
            scope_or.append('d.device_group_id = ANY(?)')
            params.append(list(scope.device_group_ids))
        clauses.append(f"({' OR '.join(scope_or)})")
    if scope.tenant_id:
        clauses.append("COALESCE(s.tenant_id, d.tenant_id, 'tenant-default') = ?")
        params.append(scope.tenant_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
    rows = conn.execute(
        f'''SELECT d.id, d.platform, d.device_category, d.role
              FROM devices d
              LEFT JOIN physical_assets pa ON pa.id = d.asset_id
              LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
              {where}
             ORDER BY d.id''',
        tuple(params),
    ).fetchall()
    return [ str(row['id']) for row in rows  if str(row['id'] or '').strip() and not is_server_device(dict(row))]

def _resolve_scope_and_devices(user, site_id: str | None = None):
    conn = get_db_connection()
    try:
        scope = _topology_asset_scope(conn, user)
        if site_id:
            _enforce_topology_site_scope(conn, user, str(site_id))
        return scope, _authorized_topology_device_ids(conn, scope)
    finally:
        conn.close()

def _filter_resolved_topology_links_to_scope(links: list[dict], device_ids: list[str] | None) -> list[dict]:
    if device_ids is None:
        return links
    allowed_ids = set(device_ids)
    return [ link for link in links  if str(link.get('source_device_id') or '') in allowed_ids  and str(link.get('target_device_id') or '') in allowed_ids]

def _enforce_topology_site_scope(conn, user, site_id: str) -> None:
    if not isinstance(user, dict) or not str(site_id or '').strip():
        return
    try:
        rack_scope_service.enforce_site(conn, user, site_id, 'view', resource_type='asset')
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        scope = _topology_asset_scope(conn, user)
        if not (scope and scope.device_group_ids):
            raise
        if scope.tenant_id:
            row = conn.execute(
                'SELECT id FROM sites WHERE (id = ? OR site_code = ? OR site_name = ?) AND tenant_id = ? '
                'ORDER BY CASE WHEN id = ? THEN 0 WHEN site_code = ? THEN 1 ELSE 2 END LIMIT 1',
                (site_id, site_id, site_id, scope.tenant_id, site_id, site_id),
            ).fetchone()
        else:
            row = conn.execute(
                'SELECT id FROM sites WHERE id = ? OR site_code = ? OR site_name = ? '
                'ORDER BY CASE WHEN id = ? THEN 0 WHEN site_code = ? THEN 1 ELSE 2 END LIMIT 1',
                (site_id, site_id, site_id, site_id, site_id),
            ).fetchone()
        if not row:
            raise exc
        rack_scope_service.enforce_device_site_scope(conn, user, str(row['id']), 'view', resource_type='asset')

def _same_key_discovery_replay(idempotency_key: str | None, *, requested_by: str, selection: dict) -> dict | None:
    if not str(idempotency_key or '').strip():
        return None
    existing = find_discovery_run_by_idempotency_key(idempotency_key or '')
    if existing is None:
        return None
    scope_payload = existing.get('scope_payload') or {}
    existing_device_ids = scope_payload.get('selected_device_ids')
    if not isinstance(existing_device_ids, list):
        existing_device_ids = scope_payload.get('device_ids')
    current_device_ids = list(selection.get('device_ids') or [])
    compatible = (
        str(existing.get('requested_by') or '') == requested_by
        and str(existing.get('scope') or '') == str(selection.get('scope') or '')
        and str(existing.get('site_id') or '') == str(selection.get('site_id') or '')
        and isinstance(existing_device_ids, list)
        and set(map(str, existing_device_ids)) == set(map(str, current_device_ids))
        and len(existing_device_ids) == len(current_device_ids)
    )
    if not compatible:
        raise HTTPException( status_code=409,  detail={'code': 'topology_idempotency_conflict', 'message': 'This idempotency key belongs to another discovery scope.'},)
    run_id = str(existing.get('id') or '')
    run_status = str(existing.get('status') or '')
    excluded_count = len(selection.get('excluded_device_ids') or [])
    if run_status in {'pending', 'running'}:
        if not bool(existing.get('has_live_lease')):
            return None
        return {
            'status': 'Discovery started in background',
            'run_id': run_id,
            'device_count': len(current_device_ids),
            'excluded_device_count': excluded_count,
            'scope': selection.get('scope'),
            'site_id': selection.get('site_id'),
        }
    return {
        'status': 'Discovery request already completed',
        'run_id': run_id,
        'device_count': int(existing.get('total_devices') or len(current_device_ids)),
        'excluded_device_count': excluded_count,
        'run_status': run_status,
    }

@router.post('/topology/discover')
async def trigger_discovery(
    request: Request,
    background_tasks: BackgroundTasks,
    payload: TopologyDiscoveryRequest | None = Body(default=None),
    idempotency_key: str | None = Header(default=None, alias='Idempotency-Key'),
    _user=require_role("Operator"),
):
    session = _get_authenticated_session(request)
    request_payload = payload or TopologyDiscoveryRequest()
    _, allowed_device_ids = _resolve_scope_and_devices(_user, request_payload.site_id or None)
    try:
        selection = select_topology_discovery_devices(
            request_payload.scope,
            site_id=request_payload.site_id,
            device_ids=request_payload.device_ids,
            allowed_device_ids=allowed_device_ids,
        )
    except ValueError as exc:
        code = str(exc)
        raise HTTPException(status_code=422, detail={'code': code, 'message': _SCOPE_ERROR_MESSAGES.get(code, code)}) from exc
    device_ids = selection['device_ids']
    if not device_ids:
        raise HTTPException(
            status_code=400,
            detail={
                'code': 'topology_scope_empty',
                'message': 'No online device with a management IP matches the requested topology discovery scope.',
                'excluded_device_ids': selection['excluded_device_ids'],
            },
        )
    requested_by = str(session.get('username') or session.get('user_id') or 'api')
    replay = _same_key_discovery_replay(idempotency_key, requested_by=requested_by, selection=selection)
    if replay is not None:
        return replay
    discovery_lease = acquire_topology_discovery_lease()
    if discovery_lease is None:
        replay = _same_key_discovery_replay(idempotency_key, requested_by=requested_by, selection=selection)
        if replay is not None:
            return replay
        raise HTTPException( status_code=409,  detail={'code': 'topology_discovery_active', 'message': 'Another topology discovery is already running.'},)
    try:
        run_id = create_discovery_run(
            device_ids=device_ids,
            requested_by=requested_by,
            scope=selection['scope'],
            site_id=selection['site_id'],
            scope_payload={
                **request_payload.model_dump(),
                'resolved_site_id': selection['site_id'],
                'selected_device_ids': device_ids,
                'excluded_device_ids': selection['excluded_device_ids'],
            },
            idempotency_key=idempotency_key or '',
        )
        existing_run = get_discovery_run(run_id)
        run_status = str((existing_run or {}).get('run', {}).get('status') or 'pending')
        if run_status not in {'pending', 'running'}:
            discovery_lease.release()
            return {
                'status': 'Discovery request already completed',
                'run_id': run_id,
                'device_count': len(device_ids),
                'excluded_device_count': len(selection['excluded_device_ids']),
                'run_status': run_status,
            }
        background_tasks.add_task(execute_discovery_run, run_id, device_ids, discovery_lease=discovery_lease)
        return {
            'status': 'Discovery started in background',
            'run_id': run_id,
            'device_count': len(device_ids),
            'excluded_device_count': len(selection['excluded_device_ids']),
            'scope': selection['scope'],
            'site_id': selection['site_id'],
        }
    except Exception:
        discovery_lease.release()
        raise

@router.get('/topology/links')
def get_links(
    limit: int | None = Query(default=None, ge=1, le=20000),
    site_id: str | None = Query(default=None),
    rack_id: str | None = Query(default=None, max_length=128),
    include_stale: bool = Query(default=False),
    _user=require_role("Viewer"),
):
    normalized_rack_id = str(rack_id or '').strip()
    device_ids: list[str] | None = None
    conn = get_db_connection()
    try:
        scope = _topology_asset_scope(conn, _user)
        authorized_device_ids = _authorized_topology_device_ids(conn, scope)
        if site_id:
            _enforce_topology_site_scope(conn, _user, str(site_id))
        if normalized_rack_id:
            rack = conn.execute(
                '''SELECT r.id, r.site_id, COALESCE(s.tenant_id, 'tenant-default') AS tenant_id, r.rack_code, s.tenant_id AS site_tenant_id
                     FROM racks r LEFT JOIN sites s ON s.id = r.site_id
                    WHERE r.id = ? OR r.rack_code = ?
                    LIMIT 1''',
                (normalized_rack_id, normalized_rack_id),
            ).fetchone()
            if not rack:
                raise HTTPException(status_code=404, detail='Rack not found')
            if isinstance(_user, dict):
                rack_scope_service.enforce_loaded_rack(_user, dict(rack), 'view', conn=conn)
            device_ids = [
                str(row['id'])
                for row in conn.execute(
                    '''SELECT DISTINCT d.id
                       FROM rack_devices rd
                       JOIN devices d ON d.asset_id = rd.asset_id
                       WHERE rd.rack_id = ?
                       ORDER BY d.id''',
                    (str(rack['id']),),
                ).fetchall()
            ]
            if authorized_device_ids is not None:
                allowed_set = set(authorized_device_ids)
                device_ids = [item for item in device_ids if item in allowed_set]
        elif authorized_device_ids is not None:
            device_ids = authorized_device_ids
        scope_key = scope.cache_key if scope is not None else 'legacy'
        cache_key = f'links:v7:{limit}:{site_id or ""}:{normalized_rack_id}:{int(include_stale)}:{scope_key}'
        cache_hit, cached = read_cache.get('topology', cache_key)
        if cache_hit:
            status_map = get_topology_collection_status(device_ids=device_ids, site_id=site_id)
            if isinstance(cached, str):
                status_json = json.dumps(status_map, ensure_ascii=False, separators=(',', ':'), default=str)
                return Response( content=f'{cached},"device_collection_status":{status_json}}}',  media_type='application/json',)
            cached_response = dict(cached)
            cached_response['device_collection_status'] = status_map
            return cached_response
        tenant_for_fallback = scope.tenant_id if scope and scope.tenant_id else 'tenant-default'
        probe_limit = None if limit is None else limit + 1
        fallback_truncated = False
        try:
            managed_links = get_current_links( limit=probe_limit, site_id=site_id, device_ids=device_ids, include_stale=include_stale, conn=conn,)
            graph_read_model = 'legacy_topology_links_aggregation'
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            managed_links, fallback_truncated = get_physical_links_with_truncation( tenant_id=tenant_for_fallback, site_id=site_id, limit=limit,  include_stale=include_stale, device_ids=device_ids,)
            graph_read_model = 'evidence_graph_fallback'
        if not managed_links:
            try:
                managed_links, fallback_truncated = get_physical_links_with_truncation( tenant_id=tenant_for_fallback, site_id=site_id, limit=limit,  include_stale=include_stale, device_ids=device_ids,)
                if managed_links:
                    graph_read_model = 'evidence_graph_physical_fallback'
            except Exception:
                managed_links = []
                fallback_truncated = False
        links_truncated = fallback_truncated or (limit is not None and len(managed_links) > limit)
        if limit is not None and len(managed_links) > limit:
            managed_links = managed_links[:limit]
        include_unmanaged = not (normalized_rack_id or (device_ids is not None and not device_ids))
        link_device_ids = sorted({
            str(link.get(k) or '').strip()
            for link in managed_links
            for k in ('source_device_id', 'target_device_id')
            if str(link.get(k) or '').strip() and not str(link.get(k) or '').startswith('unmanaged::')
        })
        aux = get_topology_links_aux_bundle(
            conn,
            site_id=site_id,
            device_ids=device_ids,
            include_stale=include_stale,
            include_unmanaged=include_unmanaged,
            link_device_ids=link_device_ids,
        )
    finally:
        conn.close()
    unmanaged = aux['unmanaged']
    resolved_links = _filter_resolved_topology_links_to_scope(unmanaged.get('resolved_links', []), device_ids)
    if resolved_links:
        existing_keys = {str(link.get('link_key') or link.get('id') or '') for link in managed_links}
        for link in resolved_links:
            lk = str(link.get('link_key') or link.get('id') or '')
            if lk and lk not in existing_keys:
                managed_links.append(link)
                existing_keys.add(lk)
    if limit is not None and len(managed_links) > limit:
        links_truncated = True
        managed_links = managed_links[:limit]
    unmanaged_links = unmanaged.get('unmanaged_links', [])
    managed_count = len(managed_links)
    decorated = decorate_topology_link_evidence(
        managed_links if not unmanaged_links else [*managed_links, *unmanaged_links],
        evidence_by_device=aux['evidence_by_device'],
        in_place=True,
    )
    if unmanaged_links:
        managed_links = decorated[:managed_count]
        unmanaged_links = decorated[managed_count:]
    node_metadata = aux['node_metadata']
    if device_ids is not None:
        scoped_ids = set(device_ids)
        node_metadata = {k: v for k, v in node_metadata.items() if k in scoped_ids}
    static_payload = {
        'links': managed_links,
        'node_metadata': node_metadata,
        'unmanaged_nodes': unmanaged.get('unmanaged_nodes', []),
        'unmanaged_links': unmanaged_links,
        'truncated': links_truncated,
        'limit': limit,
        'graph_read_model': graph_read_model,
    }
    static_prefix = json.dumps(static_payload, ensure_ascii=False, separators=(',', ':'), default=str)[:-1]
    # Cache immutable serialized str so read_cache.set/get copy.deepcopy is O(1) (0 heap/CPU)
    read_cache.set('topology', cache_key, static_prefix, TOPOLOGY_CACHE_TTL_SECONDS)
    status_json = json.dumps(aux['device_collection_status'], ensure_ascii=False, separators=(',', ':'), default=str)
    return Response( content=f'{static_prefix},"device_collection_status":{status_json}}}',  media_type='application/json',)

@router.get('/topology/sites')
def get_topology_sites(_user=require_role("Viewer")):
    scope, device_ids = _resolve_scope_and_devices(_user)
    scope_key = scope.cache_key if scope is not None else 'legacy'
    cache_hit, cached = read_cache.get('topology', f'sites:v3:{scope_key}')
    if cache_hit:
        return cached
    effective_site_ids = scope.site_ids if scope else None
    if scope and scope.device_group_ids:
        visible_site_ids = set(scope.site_ids or ())
        if device_ids:
            with get_db_connection() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AS site_id "
                    "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
                    "WHERE d.id = ANY(?)",
                    (list(device_ids),),
                ).fetchall()
                visible_site_ids.update(str(r['site_id']).strip() for r in rows if str(r['site_id'] or '').strip())
        effective_site_ids = tuple(sorted(visible_site_ids))
    response = { 'items': get_topology_site_summaries(  tenant_id=scope.tenant_id if scope else None,  site_ids=effective_site_ids,  device_ids=device_ids, )}
    read_cache.set('topology', f'sites:v3:{scope_key}', response, TOPOLOGY_CACHE_TTL_SECONDS)
    return response

@router.get('/topology/generation-status')
def get_generation_status(_user=require_role("Viewer")):
    _, device_ids = _resolve_scope_and_devices(_user)
    return get_topology_generation_status(device_ids=device_ids)

@router.get('/topology/layout')
def get_topology_layout(request: Request, _user=require_role("Viewer")):
    sess = _session_from_user_or_request(_user, request)
    with get_db_connection() as conn:
        row = conn.execute( 'SELECT layout_json, updated_at FROM topology_layouts WHERE user_id = ?',  (sess['user_id'],),).fetchone()
        if not row:
            return {'layout': {}, 'updated_at': None}
        try:
            layout = json.loads(row['layout_json'] or '{}')
        except Exception:
            layout = {}
        return {'layout': layout, 'updated_at': row['updated_at']}

@router.put('/topology/layout')
def save_topology_layout(request: Request, payload: dict = Body(...), _user=require_role("Operator")):
    sess = _session_from_user_or_request(_user, request)
    layout = payload.get('layout') if isinstance(payload, dict) else None
    if layout is None:
        raise HTTPException(status_code=400, detail='layout is required')
    try:
        serialized = json.dumps(layout)
    except TypeError as exc:
        raise HTTPException(status_code=400, detail=f'layout is not JSON serializable: {exc}')
    with get_db_connection() as conn:
        updated_at = datetime.now(timezone.utc).isoformat()
        conn.execute(
            '''INSERT INTO topology_layouts (user_id, layout_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET layout_json = excluded.layout_json, updated_at = excluded.updated_at''',
            (sess['user_id'], serialized, updated_at),
        )
        conn.commit()
        return {'success': True, 'updated_at': updated_at}

@router.get('/topology/discovery-runs')
def get_topology_discovery_runs(limit: int = 20, _user=require_role("Viewer")):
    _, device_ids = _resolve_scope_and_devices(_user)
    return list_discovery_runs(limit=max(1, min(limit, 100)), device_ids=device_ids)

@router.get('/topology/discovery-runs/{run_id}')
def get_topology_discovery_run( run_id: str,  device_limit: int = Query(default=100, ge=1, le=500),  device_offset: int = Query(default=0, ge=0),  _user=require_role("Viewer"),):
    _, device_ids = _resolve_scope_and_devices(_user)
    payload = get_discovery_run(run_id, device_limit=device_limit, device_offset=device_offset, device_ids=device_ids)
    if not payload:
        raise HTTPException(status_code=404, detail='Topology discovery run not found')
    return payload

@router.get('/topology/discovery-runs/{run_id}/evidence')
def get_topology_discovery_evidence(
    run_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    match_status: str | None = Query(default=None),
    include_raw: bool = Query(default=False),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    _, device_ids = _resolve_scope_and_devices(session)
    payload = get_discovery_evidence( run_id, limit=limit, offset=offset, match_status=match_status,  include_raw=include_raw, device_ids=device_ids,)
    if not payload:
        raise HTTPException(status_code=404, detail='Topology discovery run not found')
    return payload

@router.post('/topology/discovery-runs/{run_id}/cancel')
def cancel_topology_discovery_run(run_id: str, request: Request, _user=require_role("Operator")):
    session = _session_from_user_or_request(_user, request)
    _, device_ids = _resolve_scope_and_devices(session)
    if not get_discovery_run(run_id, device_limit=1, device_ids=device_ids) or not request_cancel_discovery_run(run_id):
        raise HTTPException(status_code=404, detail='Topology discovery run not found')
    return {'success': True, 'run_id': run_id, 'status': 'cancelling'}

@router.get('/topology/graph')
def get_evidence_graph(
    request: Request,
    view: str = Query(default='all', pattern='^(all|physical|l2|l3|logical|site|external|oob)$'),
    site_id: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=20000),
    include_stale: bool = Query(default=False),
    tenant_id: str | None = Query(default=None),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, tenant_id)
    with get_db_connection() as conn:
        topology_scope = _topology_asset_scope(conn, session)
        if site_id:
            _enforce_topology_site_scope(conn, session, site_id)
        allowed_device_ids = _authorized_topology_device_ids(conn, topology_scope)
        has_groups = True
        try:
            has_groups = ensure_evidence_graph_synced(conn, tenant_id=tenant_id)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        graph_payload = get_graph(
            tenant_id=tenant_id, view=view, site_id=site_id, limit=limit,
            include_stale=include_stale, device_ids=allowed_device_ids,
            conn=conn, include_groups=has_groups,
        )
    return Response( content=json.dumps(graph_payload, ensure_ascii=False, separators=(',', ':'), default=str),  media_type='application/json',)

@router.post('/topology/graph/rebuild')
def rebuild_evidence_graph(request: Request, payload: dict = Body(...), _user=require_role("Operator")):
    session = _session_from_user_or_request(_user, request)
    tenant_id = tenant_id_for_write(user=session)
    nodes = payload.get('nodes') if isinstance(payload.get('nodes'), list) else []
    observations = payload.get('observations') if isinstance(payload.get('observations'), list) else []
    counts = persist_graph(build_graph(nodes, observations, tenant_id=tenant_id))
    invalidate_read_cache('topology')
    return {"success": True, **counts}

@router.get('/topology/graph/edges/{edge_id}/evidence')
def get_graph_edge_evidence(
    edge_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, tenant_id)
    _, allowed_device_ids = _resolve_scope_and_devices(session)
    return { "edge_id": edge_id,  "items": get_edge_evidence(edge_id, tenant_id=tenant_id, limit=limit, device_ids=allowed_device_ids),}

@router.get('/topology/graph/history')
def get_graph_history(
    request: Request,
    tenant_id: str | None = Query(default=None),
    edge_id: str | None = Query(default=None),
    node_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, tenant_id)
    _, allowed_device_ids = _resolve_scope_and_devices(session)
    return get_topology_history( tenant_id=tenant_id, edge_id=edge_id, node_id=node_id, event_type=event_type,  limit=limit, offset=offset, device_ids=allowed_device_ids,)

@router.put('/topology/graph/edges/{edge_id}/relation')
def override_graph_relation(edge_id: str, request: Request, payload: dict = Body(...), _user=require_role("Operator")):
    session = _session_from_user_or_request(_user, request)
    relation = str(payload.get('relation_type') or '').upper()
    tenant_id = _resolve_graph_tenant(session, payload.get('tenant_id'))
    actor = str(session.get('username') or 'api')
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, tenant_id, source_node_id, target_node_id, relation_type, direction, "
            "semantic_relation, metadata_json, is_manual FROM topology_edges WHERE id = ? AND tenant_id = ?",
            (edge_id, tenant_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Topology edge not found')
        before = dict(row)
        try:
            metadata = json.loads(row['metadata_json'] or '{}')
        except Exception:
            metadata = {}
        updated = apply_relation_override({
            "id": before['id'], "tenant_id": before['tenant_id'],
            "source_node_id": before['source_node_id'], "target_node_id": before['target_node_id'],
            "relation_type": before['relation_type'], "direction": before['direction'],
            "semantic_relation": before.get('semantic_relation') or '',
            "metadata": metadata, "is_manual": before.get('is_manual') or 0,
        }, relation_type=relation, actor=actor)
        now_str = datetime.now(timezone.utc).isoformat()
        meta_str = json.dumps(updated['metadata'], ensure_ascii=False)
        conn.execute(
            "UPDATE topology_edges SET relation_type = ?, semantic_relation = ?, is_manual = 1, "
            "manual_confirmed = 1, metadata_json = ?, updated_at = ? WHERE id = ? AND tenant_id = ?",
            (updated['relation_type'], updated.get('semantic_relation') or '', meta_str, now_str, edge_id, tenant_id),
        )
        try:
            conn.execute(
                "UPDATE topology_relations SET relation_type = ?, semantic_relation = ?, is_manual = 1, "
                "metadata_json = ?, updated_at = ? WHERE edge_id = ? AND tenant_id = ?",
                (updated['relation_type'], updated.get('semantic_relation') or '', meta_str, now_str, edge_id, tenant_id),
            )
        except Exception:
            pass
        conn.commit()
    invalidate_read_cache('topology')
    try:
        record_manual_relation_override(
            edge_id, tenant_id=tenant_id,
            before={ 'relation_type': before.get('relation_type'),  'semantic_relation': before.get('semantic_relation') or '',  'is_manual': before.get('is_manual') or 0,},
            after={ 'relation_type': updated['relation_type'],  'semantic_relation': updated.get('semantic_relation') or '',  'is_manual': 1, 'manual_confirmed': 1,},
            actor=actor,
        )
    except Exception:
        pass
    return {"success": True, "edge_id": edge_id, "relation_type": updated['relation_type'], "is_manual": True}

@router.put('/topology/graph/nodes/{node_id}/layout')
def override_graph_layout(node_id: str, request: Request, payload: dict = Body(...), _user=require_role("Operator")):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, payload.get('tenant_id'))
    try:
        override = apply_layout_override(payload.get('layout') or {}, x=float(payload['x']), y=float(payload['y']))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail='x and y must be finite numbers') from exc
    actor = str(session.get('username') or 'api')
    with get_db_connection() as conn:
        row = conn.execute( "SELECT id, layout_override_json FROM topology_nodes WHERE id = ? AND tenant_id = ?",  (node_id, tenant_id),).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Topology node not found')
        try:
            before = json.loads(row['layout_override_json'] or '{}')
        except Exception:
            before = {}
        saved_layout = {**override, 'updated_by': actor}
        conn.execute(
            "UPDATE topology_nodes SET layout_override_json = ?, updated_at = ? WHERE id = ? AND tenant_id = ?",
            (json.dumps(saved_layout, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), node_id, tenant_id),
        )
        conn.commit()
    invalidate_read_cache('topology')
    try:
        record_manual_layout_override(node_id, tenant_id=tenant_id, before=before, after=saved_layout, actor=actor)
    except Exception:
        pass
    return {"success": True, "node_id": node_id, "layout": override}


@router.post('/topology/impact-analysis')
def run_topology_impact_analysis(
    request: Request,
    payload: TopologyImpactAnalysisRequest = Body(...),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, payload.tenant_id)
    target_node_id = str(payload.target_node_id or '').strip() or None
    target_device_id = str(payload.target_device_id or '').strip() or None
    target_edge_id = str(payload.target_edge_id or '').strip() or None
    target_edge_ids = [str(e).strip() for e in (payload.target_edge_ids or []) if str(e or '').strip()] or None
    if not (target_node_id or target_device_id or target_edge_id or target_edge_ids):
        raise HTTPException(
            status_code=422,
            detail={'code': 'impact_target_required', 'message': 'A target node, device, or edge is required.'},
        )
    site_id = str(payload.site_id or '').strip() or None
    with get_db_connection() as conn:
        lic_status = _require_topology_license(conn)
        include_alerts = _is_alerts_entitled(lic_status)
        scope = _topology_asset_scope(conn, session)
        if site_id:
            _enforce_topology_site_scope(conn, session, site_id)
        allowed_device_ids = _authorized_topology_device_ids(conn, scope)
        return analyze_topology_impact(
            conn,
            tenant_id=tenant_id,
            target_node_id=target_node_id,
            target_device_id=target_device_id,
            target_edge_id=target_edge_id,
            target_edge_ids=target_edge_ids,
            site_id=site_id,
            device_ids=allowed_device_ids,
            include_stale=bool(payload.include_stale),
            include_alerts=include_alerts,
            page=payload.page,
            page_size=payload.page_size,
            timeout_ms=payload.timeout_ms,
        )


@router.post('/topology/path-verify')
def run_topology_path_verify(
    request: Request,
    payload: TopologyPathVerifyRequest = Body(...),
    _user=require_role("Viewer"),
):
    session = _session_from_user_or_request(_user, request)
    tenant_id = _resolve_graph_tenant(session, payload.tenant_id)
    source = str(payload.source or '').strip()
    destination = str(payload.destination or '').strip()
    if not source or not destination:
        raise HTTPException(
            status_code=422,
            detail={'code': 'path_endpoints_required', 'message': 'Both source and destination are required.'},
        )
    site_id = str(payload.site_id or '').strip() or None
    vrf = str(payload.vrf or '').strip() or None
    with get_db_connection() as conn:
        _require_topology_license(conn)
        scope = _topology_asset_scope(conn, session)
        if site_id:
            _enforce_topology_site_scope(conn, session, site_id)
        allowed_device_ids = _authorized_topology_device_ids(conn, scope)
        return verify_topology_path(
            conn,
            tenant_id=tenant_id,
            source=source,
            destination=destination,
            vrf=vrf,
            address_family=payload.address_family,
            time_window_minutes=payload.time_window_minutes,
            device_ids=allowed_device_ids,
            max_hops=payload.max_hops,
        )
