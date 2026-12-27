"""IPAM API — IP/VLAN resource management endpoints."""
from contextlib import contextmanager
import ipaddress as _ipaddress
import logging
from typing import Literal
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from core.rbac import authorize_resource, enforce_resource_scope, require_permission, require_role
from core.tenant_policy import DEFAULT_TENANT_ID, TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from schemas.schemas import (
    AddressSpaceCreate, BatchPrefixDeletePreviewRequest, BatchPrefixDeleteRequest, BatchPrefixNetworkTypeUpdate,
    DHCPLeaseCreate, DHCPLeaseUpdate, IPAddressBatchImportRequest, IPAddressCreate, IPAddressUpdate,
    IPAMDiscoveryMACCalibrationRequest, IPAMDiscoveryRegistrationRequest,
    IPAMFHRPGroupCreate, IPAMFHRPGroupListResponse, IPAMFHRPGroupMemberAdd,
    IPAMFHRPGroupResponse, IPAMFHRPGroupUpdate, IPAMFHRPVIPAttach,
    IPAMRoutingContextCreate, IPAMRoutingContextUpdate, IPPoolCreate, IPPoolUpdate,
    MovePrefixAddressSpaceRequest, PrefixAddressSpaceBatchPreviewRequest, PrefixCreate, PrefixUpdate,
    ResolvePrefixAddressSpaceBatchRequest, ResolvePrefixAddressSpaceRequest, VIPCreate, VIPUpdate,
)
from services.audit_service import log_audit_event
from services.ipam_address_space_service import (
    create_address_space, list_address_spaces, move_prefix_address_space,
    preview_prefix_address_space, preview_prefix_address_space_batch, preview_prefix_address_space_move,
    resolve_prefix_address_space, resolve_prefix_address_space_batch,
)
from services.ipam_current_fhrp_observation_service import get_current_fhrp_collection_states
from services.ipam_current_fhrp_projection_service import list_current_fhrp_observation_projection
from services.ipam_discovery_service import (
    calibrate_current_endpoint_mac, get_current_discovered_endpoint,
    list_current_discovered_endpoints, register_current_endpoint_observation,
)
from services.ipam_fhrp_group_service import (
    add_fhrp_group_member, attach_fhrp_group_vip, create_fhrp_group, delete_fhrp_group,
    detach_fhrp_group_vip, get_fhrp_device_scope, get_fhrp_group, get_fhrp_group_scope,
    get_fhrp_member_scope, get_fhrp_vip_scope, list_fhrp_groups, remove_fhrp_group_member,
    update_fhrp_group,
)
from services.ipam_native_models_service import (
    assign_vlan_to_group, create_aggregate, create_asn, create_rir, create_route_target,
    create_vlan_group, delete_aggregate, delete_asn, delete_rir, delete_route_target,
    delete_vlan_group, get_vrf_route_targets, list_aggregates, list_asns, list_rirs,
    list_route_targets, list_vlan_groups, set_vrf_route_targets,
)
from services.ipam_read_cache import bump_ipam_read_cache
from services.ipam_routing_context_service import (
    create_device_routing_context, get_routing_context_device_scope, get_routing_context_scope,
    list_device_routing_context_candidates, list_device_routing_contexts, update_device_routing_context,
)
from services.ipam_service import (
    allocate_next_address, audit_ipam_scope_integrity, batch_update_subnet_network_type,
    create_address, create_lease, create_pool, create_subnet, create_vip,
    delete_address, delete_lease, delete_pool, delete_subnet, delete_subnets, delete_vip,
    detect_conflicts, generate_interface_prefixes, get_address_detail, get_ipam_reconciliation,
    attach_ipam_asset_matches, get_matrix_availability, get_next_available_ip_details, get_next_available_prefix, get_prefix_gateway_candidates,
    get_subnets_tree, get_utilization_analytics, ipam_summary,
    list_addresses, list_ip_inventory, list_leases, list_pools, list_subnets, list_vips,
    preview_delete_subnet, preview_delete_subnets, preview_interface_prefix_import, preview_interface_prefixes,
    rebuild_prefixes_hierarchy, release_address, reserve_address,
    update_address, update_lease, update_pool, update_subnet, update_vip,
)
from services.prefix_discovery_service import get_prefix_classification_summary
logger = logging.getLogger(__name__)
@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
_CACHE_EXEMPT_POST_SUFFIXES = (
    '/ipam/prefixes/interface-import-preview',
    '/ipam/subnets/address-space-batch-preview',
    '/ipam/subnets/batch-delete-preview',
)
def _invalidate_ipam_read_cache_on_write(request: Request):
    method = request.method.upper()
    path = request.url.path.rstrip('/')
    is_write = method in {'POST', 'PUT', 'PATCH', 'DELETE'} and not (
        method == 'POST' and any(path.endswith(suffix) for suffix in _CACHE_EXEMPT_POST_SUFFIXES)
    )
    try:
        yield
    finally:
        if is_write and not getattr(request.state, 'skip_ipam_cache_invalidation', False):
            bump_ipam_read_cache()
router = APIRouter(dependencies=[Depends(_invalidate_ipam_read_cache_on_write)])
_SCOPE_SPECS = {
    'prefix': ("SELECT tenant_id, site_id FROM prefixes WHERE id = ?", 'Prefix not found'),
    'pool': ("SELECT prefix.tenant_id, prefix.site_id FROM ipam_pools pool JOIN prefixes prefix ON prefix.id = pool.prefix_id WHERE pool.id = ?", 'IP Pool not found'),
    'vip': ("SELECT COALESCE(prefix.tenant_id, vip.tenant_id) AS tenant_id, prefix.site_id FROM ipam_vips vip LEFT JOIN prefixes prefix ON prefix.id = vip.prefix_id WHERE vip.id = ?", 'VIP not found'),
    'lease': ("SELECT COALESCE(prefix.tenant_id, lease.tenant_id) AS tenant_id, prefix.site_id FROM ipam_dhcp_leases lease LEFT JOIN ipam_pools pool ON pool.id = lease.pool_id LEFT JOIN prefixes prefix ON prefix.id = pool.prefix_id WHERE lease.id = ?", 'DHCP Lease not found'),
    'address': ("SELECT p.tenant_id, p.site_id FROM ip_addresses ip JOIN prefixes p ON p.id = ip.subnet_id WHERE ip.id = ?", 'Address not found'),
}
_PENDING_RESOURCE_SQL = {
    'ipam_vips': "SELECT DISTINCT COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM ipam_vips WHERE prefix_id IS NULL AND address_space_id IS NULL",
    'ipam_dhcp_leases': "SELECT DISTINCT COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM ipam_dhcp_leases WHERE pool_id IS NULL AND address_space_id IS NULL",
}
_ROUTING_CONTEXT_FIELDS = (
    'id', 'device_id', 'device_name', 'context_source', 'context_type', 'local_context_key',
    'local_context_name', 'address_space_id', 'address_space_name', 'address_space_kind',
    'vrf_id', 'status', 'revision', 'last_verified_at', 'created_at', 'updated_at',
)
_FHRP_GROUP_FIELDS = (
    'id', 'address_space_id', 'address_space_name', 'group_type', 'protocol', 'group_id',
    'display_name', 'status',
)
_FHRP_MEMBER_FIELDS = (
    'id', 'group_id', 'device_id', 'device_name', 'interface_id', 'interface_name',
    'normalized_interface_name', 'role', 'priority', 'status', 'revision', 'created_at', 'updated_at',
)
_FHRP_VIP_FIELDS = ('vip_id', 'address', 'vip_type', 'status', 'address_space_id', 'tenant_id', 'prefix_id', 'revision')
def _normalize_idempotency_key(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None
def _normalize_expected_revision(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HTTPException(status_code=422, detail='expected_revision must be a positive integer')
    return value
def _ipam_audit_context(user: dict) -> dict:
    return {
        'actor_id': user.get('id') or user.get('user_id'),
        'actor_username': user.get('username'),
        'actor_role': user.get('role'),
        'request_id': user.get('request_id'),
    }
def _is_stale_revision_error(exc: ValueError) -> bool:
    return 'revision is stale' in str(exc).casefold()
def _call_409(fn, *args, not_found: str | None = None, lookup_404: bool = False, value_status: int = 409, value_status_fn=None, **kwargs):
    try:
        result = fn(*args, **kwargs)
    except LookupError as exc:
        if lookup_404:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise
    except ValueError as exc:
        code = value_status_fn(exc) if value_status_fn else value_status
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    if not_found is not None and not result:
        raise HTTPException(status_code=404, detail=not_found)
    return result
def _call_idempotent_write(fn, *args, user: dict, idempotency_key: str | None = None, not_found: str | None = None, **kwargs):
    extra = {'idempotency_key': _normalize_idempotency_key(idempotency_key)} if idempotency_key is not None else {}
    return _call_409(fn, *args, **extra, audit_context=_ipam_audit_context(user), not_found=not_found, **kwargs)
def _delete_bool(delete_fn, resource_id: str, user: dict, label: str) -> dict:
    if not delete_fn(resource_id, tenant_id=tenant_id_for_write(user=user)):
        raise HTTPException(status_code=404, detail=f'{label} not found')
    return {'ok': True}

class AllocationRequest(BaseModel):
    hostname: str = ''
    device_id: str = ''
    interface_id: str = ''
    interface_name: str = ''
    mac_address: str = ''
    device_type: str = ''
    purpose: str = ''
    info_point: str = Field(default='', max_length=128)
    department: str = Field(default='', max_length=128)
    owner: str = Field(default='', max_length=128)
    pool_id: str = ''
    requested_by: str = ''
    expires_at: str = ''
    status: str = 'allocated'

class ReservationRequest(AllocationRequest):
    address: str
    @field_validator('address')
    @classmethod
    def validate_host_address(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if '/' in normalized:
            raise ValueError('address must be a host IP without a CIDR prefix length')
        try:
            return str(_ipaddress.ip_address(normalized))
        except ValueError as exc:
            raise ValueError('address must be a valid host IP') from exc

class ReleaseRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    released_by: str = ''

class InterfacePrefixGenerateRequest(BaseModel):
    candidate_ids: list[str] | None = None
    all_pending: bool = False
    vrf_overrides: dict[str, str] = Field(default_factory=dict)
    address_space_overrides: dict[str, str] = Field(default_factory=dict)

class InterfacePrefixImportPreviewRequest(BaseModel):
    candidate_ids: list[str] = Field(min_length=1)
    address_space_overrides: dict[str, str] = Field(default_factory=dict)
def _query_scope(sql: str, resource_id: str, not_found_detail: str) -> dict:
    with _db() as conn:
        row = conn.execute(sql, (resource_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=not_found_detail)
        return {'tenant_id': row['tenant_id'], 'site_id': row['site_id']}
def _prefix_scope(subnet_id: str) -> dict:
    return _query_scope(*_SCOPE_SPECS['prefix'][:1], subnet_id, _SCOPE_SPECS['prefix'][1])
def _pool_prefix_scope(pool_id: str) -> dict:
    return _query_scope(*_SCOPE_SPECS['pool'][:1], pool_id, _SCOPE_SPECS['pool'][1])
def _vip_scope(vip_id: str) -> dict:
    return _query_scope(*_SCOPE_SPECS['vip'][:1], vip_id, _SCOPE_SPECS['vip'][1])
def _lease_scope(lease_id: str) -> dict:
    return _query_scope(*_SCOPE_SPECS['lease'][:1], lease_id, _SCOPE_SPECS['lease'][1])
def _address_scope(address_id: str) -> dict:
    return _query_scope(*_SCOPE_SPECS['address'][:1], address_id, _SCOPE_SPECS['address'][1])
def _enforce_prefix_address_space_read_scope(user: dict, subnet_id: str) -> None:
    with _db() as conn:
        row = conn.execute('SELECT tenant_id, address_space_id FROM prefixes WHERE id = ?', (subnet_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Prefix not found')
    if space_id := str(row['address_space_id'] or '').strip():
        _enforce_address_space_scope(user, space_id, str(row['tenant_id'] or DEFAULT_TENANT_ID), 'view')
def _visible_pending_resource_tenants(user: dict, table_name: str) -> list[str]:
    tenant_scope = tenant_scope_for_user(user)
    if tenant_scope is not None:
        candidates = [str(tenant_scope)]
    else:
        sql = _PENDING_RESOURCE_SQL.get(table_name)
        if not sql:
            raise ValueError('Unsupported pending IPAM resource table')
        with _db() as conn:
            candidates = [str(r['tenant_id']) for r in conn.execute(sql).fetchall()]
    return sorted({tid for tid in candidates if authorize_resource(user, 'prefix', 'view', tenant_id=tid)})
def _is_unrestricted_system_admin(user: dict) -> bool:
    return user.get('role') == 'Administrator' and (not user.get('tenant_id') or user.get('role_profile') == 'System Administrator')
def _authorized_ipam_prefix_ids(user: dict, permission: str) -> list[str] | None:
    if _is_unrestricted_system_admin(user):
        return None
    tenant_scope = tenant_scope_for_user(user)
    with _db() as conn:
        rows = conn.execute('SELECT id, tenant_id, site_id FROM prefixes ORDER BY id').fetchall()
        scoped_rows = [r for r in rows if tenant_scope is None or str(r['tenant_id'] or DEFAULT_TENANT_ID) == tenant_scope]
        candidate_scopes = {(str(r['tenant_id'] or DEFAULT_TENANT_ID), str(r['site_id'] or '')) for r in scoped_rows}
        user_id = str(user.get('id') or user.get('user_id') or '')
        has_explicit_scopes = True
        if len(candidate_scopes) > 1 and user_id:
            try:
                has_explicit_scopes = conn.execute(
                    "SELECT 1 FROM user_resource_scopes WHERE user_id = ? AND resource_type IN ('prefix', '*') LIMIT 1",
                    (user_id,),
                ).fetchone() is not None
            except Exception:
                has_explicit_scopes = True
        if not has_explicit_scopes:
            allowed_tenants = {t for t in {s[0] for s in candidate_scopes} if authorize_resource(user, 'prefix', permission, tenant_id=t, site_id=None, conn=conn)}
            allowed_scopes = {s for s in candidate_scopes if s[0] in allowed_tenants}
        else:
            allowed_scopes = {s for s in candidate_scopes if authorize_resource(user, 'prefix', permission, tenant_id=s[0], site_id=s[1] or None, conn=conn)}
        return [str(r['id']) for r in scoped_rows if (str(r['tenant_id'] or DEFAULT_TENANT_ID), str(r['site_id'] or '')) in allowed_scopes]
def _authorized_ipam_pool_ids(user: dict, permission: str) -> list[str] | None:
    if _is_unrestricted_system_admin(user):
        return None
    prefix_ids = _authorized_ipam_prefix_ids(user, permission)
    if prefix_ids is None:
        return None
    if not prefix_ids:
        return []
    with _db() as conn:
        rows = conn.execute(f"SELECT id FROM ipam_pools WHERE prefix_id IN ({','.join('?' for _ in prefix_ids)}) ORDER BY id", tuple(prefix_ids)).fetchall()
        return [str(r['id']) for r in rows]
def _ipam_current_visible_scopes(user: dict, *, resource_type: str = 'ip_address', action: str = 'view') -> set[tuple[str, str]] | None:
    if _is_unrestricted_system_admin(user):
        return None
    with _db() as conn:
        candidates: set[tuple[str, str]] = {(str(r['tenant_id'] or DEFAULT_TENANT_ID), str(r['id'] or '')) for r in conn.execute('SELECT id, tenant_id FROM sites').fetchall()}
        for sql in (
            "SELECT DISTINCT COALESCE(NULLIF(tenant_id, ''), ?) AS tenant_id, COALESCE(site_id, '') AS site_id FROM prefixes",
            "SELECT DISTINCT COALESCE(NULLIF(s.tenant_id, ''), ?) AS tenant_id, COALESCE(e.site, '') AS site_id FROM network_endpoints e LEFT JOIN sites s ON s.id = e.site WHERE e.is_active = 1",
        ):
            candidates.update((str(r['tenant_id'] or ''), str(r['site_id'] or '')) for r in conn.execute(sql, (DEFAULT_TENANT_ID,)).fetchall())
        if not candidates:
            candidates.add((DEFAULT_TENANT_ID, ''))
        return {s for s in candidates if authorize_resource(user, resource_type, action, tenant_id=s[0] or None, site_id=s[1] or None, conn=conn)}
def _delete_scoped(resource_id: str, expected_revision: object, user: dict, scope_fn, resource_type: str, delete_fn, not_found: str) -> dict:
    rev = _normalize_expected_revision(expected_revision)
    enforce_resource_scope(user, resource_type, 'delete', **scope_fn(resource_id))
    _call_idempotent_write(delete_fn, resource_id, expected_revision=rev, user=user, not_found=not_found)
    return {'ok': True}
def _update_scoped(resource_id: str, fields: dict, user: dict, scope_fn, resource_type: str, update_fn, not_found: str, *, target_scope_key: str | None = None, target_scope_fn=None) -> dict:
    enforce_resource_scope(user, resource_type, 'update', **scope_fn(resource_id))
    if target_scope_key and str(fields.get(target_scope_key) or '').strip():
        enforce_resource_scope(user, resource_type, 'update', **target_scope_fn(fields[target_scope_key]))
    _call_idempotent_write(update_fn, resource_id, user=user, not_found=not_found, **fields)
    return {'ok': True}
def _allocate_or_reserve(subnet_id: str, body: AllocationRequest, idempotency_key: str | None, user: dict, action: str, fn, *, strip_status: bool = False, blank_pool_none: bool = False):
    enforce_resource_scope(user, 'ip_address', action, **_prefix_scope(subnet_id))
    values = body.model_dump()
    if values.get('pool_id'):
        enforce_resource_scope(user, 'ip_address', action, **_pool_prefix_scope(values['pool_id']))
    if strip_status:
        values.pop('status', None)
    if blank_pool_none:
        values['pool_id'] = values['pool_id'] or None
    values['requested_by'] = values['requested_by'] or user.get('username', '')
    return _call_idempotent_write(fn, subnet_id, user=user, idempotency_key=idempotency_key or '', **values)
def _reconcile_action(body, user: dict, *, id_key: str, scope_fn, action: str, tenant_err: str, confirm_err: str, fn, extra: dict):
    values = body.model_dump()
    target_scope = scope_fn(values[id_key])
    if TENANT_ISOLATION_ENABLED and tenant_id_for_write(requested=None, user=user) != str(target_scope.get('tenant_id') or DEFAULT_TENANT_ID):
        raise HTTPException(status_code=403, detail=tenant_err)
    enforce_resource_scope(user, 'ip_address', action, **target_scope)
    return _call_409(
        fn, **values, **extra, audit_context=_ipam_audit_context(user),
        lookup_404=True, value_status_fn=lambda exc: 422 if str(exc) == confirm_err else 409,
    )
def _address_space_has_site_permission(user: dict, address_space_id: str, tenant_id: str, action: str, *, conn=None) -> bool:
    sql = "SELECT DISTINCT site_id FROM prefixes WHERE address_space_id = ? AND COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') = ? AND COALESCE(site_id, '') <> ''"
    if conn is not None:
        rows = conn.execute(sql, (address_space_id, tenant_id)).fetchall()
        return any(authorize_resource(user, 'prefix', action, tenant_id=tenant_id, site_id=r['site_id'], conn=conn) for r in rows)
    with _db() as db_conn:
        rows = db_conn.execute(sql, (address_space_id, tenant_id)).fetchall()
        return any(authorize_resource(user, 'prefix', action, tenant_id=tenant_id, site_id=r['site_id'], conn=db_conn) for r in rows)
def _address_space_has_site_view(user: dict, address_space_id: str, tenant_id: str, *, conn=None) -> bool:
    return _address_space_has_site_permission(user, address_space_id, tenant_id, 'view', conn=conn)
def _address_space_fully_visible_to_user(user: dict, address_space_id: str, tenant_id: str, action: str, *, conn=None) -> bool:
    from services.ipam_snapshot_write_service import ROUTING_CONTEXT_RESOLVED_CTE, ROUTING_CONTEXT_RESOLVED_JOIN
    def _eval(c) -> bool:
        rows = c.execute(
            "SELECT DISTINCT COALESCE(site_id, '') AS site_id FROM prefixes WHERE address_space_id = ? AND COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') = ?",
            (address_space_id, tenant_id),
        ).fetchall()
        scope_candidates = {(str(tenant_id), str(r['site_id'] or '')) for r in rows}
        ctx_rows = c.execute(
            """SELECT DISTINCT COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') AS tenant_id,
                      COALESCE(asset.site_id, device.site_id, '') AS site_id
                 FROM ipam_device_routing_contexts context
                 JOIN devices device ON device.id = context.device_id
                 LEFT JOIN physical_assets asset ON asset.id = device.asset_id
                WHERE context.address_space_id = ? AND context.status = 'active'""",
            (address_space_id,),
        ).fetchall()
        scope_candidates.update((str(r['tenant_id'] or ''), str(r['site_id'] or '')) for r in ctx_rows)
        ep_rows = c.execute(
            f"""{ROUTING_CONTEXT_RESOLVED_CTE}
                SELECT DISTINCT COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') AS tenant_id,
                       COALESCE(asset.site_id, device.site_id, '') AS site_id
                  FROM ipam_current_endpoint_observations AS observation
                  JOIN ipam_endpoint_collection_states AS state
                    ON state.device_id = observation.source_device_id
                   AND state.observation_source = observation.observation_source
                   AND state.context_source = observation.context_source
                   AND state.context_type = observation.context_type
                   AND state.local_context_key = observation.local_context_key
                   AND state.last_success_generation = observation.generation
                  JOIN devices AS device ON device.id = observation.source_device_id
                  LEFT JOIN physical_assets AS asset ON asset.id = device.asset_id{ROUTING_CONTEXT_RESOLVED_JOIN}
                 WHERE observation.observation_source IN ('arp', 'ndp')
                   AND resolved_mapping.address_space_id = ?""",
            (address_space_id,),
        ).fetchall()
        scope_candidates.update((str(r['tenant_id'] or tenant_id), str(r['site_id'] or '')) for r in ep_rows)
        iface_rows = c.execute(
            """WITH current_addresses AS (
                   SELECT a.device_id, a.context_source, a.context_type, a.local_context_key
                     FROM cmdb_device_interface_address_observations a
                     JOIN cmdb_collection_snapshots s ON s.device_id = a.device_id AND s.domain = 'interface_inventory' AND s.successful_generation = a.generation
                   UNION ALL
                   SELECT i.device_id, 'cli'::text, 'unknown'::text, ''::text
                     FROM cmdb_device_interface_observations i
                     JOIN cmdb_collection_snapshots s ON s.device_id = i.device_id AND s.domain = 'interface_inventory' AND s.successful_generation = i.generation
                    WHERE COALESCE(i.ip_address, '') <> ''
                      AND NOT EXISTS (
                          SELECT 1 FROM cmdb_device_interface_address_observations a
                           WHERE a.device_id = i.device_id AND a.normalized_interface_name = i.normalized_interface_name AND a.generation = i.generation
                      )
               )
               SELECT DISTINCT COALESCE(NULLIF(btrim(d.tenant_id), ''), 'tenant-default') AS tenant_id,
                      COALESCE(pa.site_id, d.site_id, '') AS site_id
                 FROM current_addresses observation
                 JOIN devices d ON d.id = observation.device_id
                 LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                 LEFT JOIN LATERAL (
                     SELECT COUNT(*) AS mapping_count, CASE WHEN COUNT(*) = 1 THEN MIN(c.address_space_id) END AS address_space_id
                       FROM ipam_device_routing_contexts c
                       JOIN ipam_address_spaces sp ON sp.id = c.address_space_id
                      WHERE c.device_id = observation.device_id AND c.context_source = observation.context_source
                        AND (c.local_context_key = observation.local_context_key OR (observation.context_type = 'unknown' AND btrim(observation.local_context_key) = '' AND c.context_type = 'global' AND c.local_context_key = '--'))
                        AND c.status = 'active' AND sp.status = 'active' AND sp.security_tenant_id = COALESCE(d.tenant_id, 'tenant-default')
                        AND ((c.context_type = observation.context_type AND ((c.context_type = 'vrf' AND sp.kind = 'vrf') OR (c.context_type = 'global' AND sp.kind = 'global')))
                          OR (observation.context_type = 'unknown' AND ((btrim(observation.local_context_key) <> '' AND c.context_type IN ('vrf', 'global')) OR (btrim(observation.local_context_key) = '' AND c.context_type = 'global' AND c.local_context_key = '--'))
                              AND ((c.context_type = 'vrf' AND sp.kind = 'vrf') OR (c.context_type = 'global' AND sp.kind = 'global'))))
                 ) rm ON TRUE
                WHERE rm.mapping_count = 1 AND rm.address_space_id = ?""",
            (address_space_id,),
        ).fetchall()
        scope_candidates.update((str(r['tenant_id'] or tenant_id), str(r['site_id'] or '')) for r in iface_rows)
        fhrp_dev_ids = [
            str(r['device_id'])
            for r in c.execute(
                """SELECT DISTINCT f.device_id
                     FROM ipam_current_fhrp_observations f
                     JOIN ipam_device_routing_contexts ctx ON ctx.device_id = f.device_id
                    WHERE ctx.address_space_id = ? AND ctx.status = 'active'""",
                (address_space_id,),
            ).fetchall()
            if r['device_id']
        ]
        if fhrp_dev_ids:
            for row in list_current_fhrp_observation_projection(c, device_ids=fhrp_dev_ids):
                if str(row.get('address_space_id') or '') == address_space_id:
                    scope_candidates.add((str(row.get('tenant_id') or tenant_id), str(row.get('site_id') or '')))
        return bool(scope_candidates) and all(authorize_resource(user, 'prefix', action, tenant_id=st, site_id=ss or None, conn=c) for st, ss in scope_candidates)
    if conn is not None:
        return _eval(conn)
    with _db() as db_conn:
        return _eval(db_conn)
def _address_space_scope_allowed(user: dict, address_space_id: str, tenant_id: str, action: str, *, conn=None) -> bool:
    return authorize_resource(user, 'prefix', action, tenant_id=tenant_id, conn=conn) or _address_space_fully_visible_to_user(user, address_space_id, tenant_id, action, conn=conn)
def _enforce_address_space_scope(user: dict, address_space_id: str, tenant_id: str, action: str, *, conn=None) -> None:
    if not _address_space_scope_allowed(user, address_space_id, tenant_id, action, conn=conn):
        enforce_resource_scope(user, 'prefix', action, tenant_id=tenant_id, conn=conn)
def _routing_context_response(item: dict) -> dict:
    return {f: item[f] for f in _ROUTING_CONTEXT_FIELDS}

@router.get('/ipam/address-spaces')
def api_list_address_spaces(user=require_permission('prefix', 'view')):
    spaces = list_address_spaces(security_tenant_id=tenant_scope_for_user(user))
    tenant_cache: dict[str, bool] = {}
    with _db() as conn:
        visible = []
        for item in spaces:
            tid = item['security_tenant_id']
            if tid not in tenant_cache:
                tenant_cache[tid] = authorize_resource(user, 'prefix', 'view', tenant_id=tid, conn=conn)
            if tenant_cache[tid] or _address_space_has_site_view(user, item['id'], tid, conn=conn):
                visible.append(item)
        return {'items': visible}

@router.get('/ipam/routing-contexts/candidates')
def api_list_routing_context_candidates(device_id: str = Query(..., min_length=1), user=require_permission('prefix', 'view')):
    normalized_device_id, user_tenant = device_id.strip(), tenant_scope_for_user(user)
    device_scope = get_routing_context_device_scope(normalized_device_id)
    if not device_scope or (user_tenant is not None and device_scope['tenant_id'] != user_tenant):
        raise HTTPException(status_code=404, detail='Device not found in this security tenant')
    enforce_resource_scope(user, 'prefix', 'view', tenant_id=device_scope['tenant_id'], site_id=device_scope['site_id'])
    return {'items': list_device_routing_context_candidates(device_id=normalized_device_id, security_tenant_id=user_tenant)}

@router.get('/ipam/routing-contexts')
def api_list_routing_contexts(device_id: str | None = Query(None), user=require_permission('prefix', 'view')):
    items = list_device_routing_contexts(device_id=(device_id.strip() if isinstance(device_id, str) else None) or None, security_tenant_id=tenant_scope_for_user(user))
    tenant_cache: dict[str, bool] = {}
    space_cache: dict[tuple[str, str], bool] = {}
    visible = []
    with _db() as conn:
        for item in items:
            tenant_id = str(item['_security_tenant_id'] or DEFAULT_TENANT_ID)
            if tenant_id != str(item['_address_space_tenant_id'] or ''):
                continue
            if not authorize_resource(user, 'prefix', 'view', tenant_id=tenant_id, site_id=item.get('_site_id'), conn=conn):
                continue
            if tenant_id not in tenant_cache:
                tenant_cache[tenant_id] = authorize_resource(user, 'prefix', 'view', tenant_id=tenant_id, conn=conn)
            if tenant_cache[tenant_id]:
                visible.append(_routing_context_response(item))
                continue
            sp_key = (str(item['address_space_id'] or ''), tenant_id)
            if sp_key not in space_cache:
                space_cache[sp_key] = _address_space_has_site_view(user, sp_key[0], tenant_id, conn=conn)
            if space_cache[sp_key]:
                visible.append(_routing_context_response(item))
    return {'items': visible}

@router.post('/ipam/routing-contexts', status_code=201)
def api_create_routing_context(body: IPAMRoutingContextCreate, user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    device_scope = get_routing_context_device_scope(body.device_id)
    if not device_scope or device_scope['tenant_id'] != tenant_id:
        raise HTTPException(status_code=404, detail='Device not found in this security tenant')
    enforce_resource_scope(user, 'prefix', 'create', tenant_id=device_scope['tenant_id'], site_id=device_scope['site_id'])
    _enforce_address_space_scope(user, body.address_space_id, tenant_id, 'create')
    return _routing_context_response(_call_idempotent_write(create_device_routing_context, **body.model_dump(), security_tenant_id=tenant_id, user=user))

@router.put('/ipam/routing-contexts/{context_id}')
def api_update_routing_context(context_id: str, body: IPAMRoutingContextUpdate, user=require_permission('prefix', 'update')):
    tenant_id = tenant_id_for_write(user=user)
    scope = get_routing_context_scope(context_id)
    if not scope or scope['tenant_id'] != tenant_id:
        raise HTTPException(status_code=404, detail='Routing-context mapping not found')
    enforce_resource_scope(user, 'prefix', 'update', tenant_id=scope['tenant_id'], site_id=scope['site_id'])
    _enforce_address_space_scope(user, str(scope['address_space_id'] or ''), tenant_id, 'update')
    fields = body.model_dump(exclude_unset=True)
    if 'address_space_id' in fields:
        if fields['address_space_id'] is None:
            raise HTTPException(status_code=422, detail='address_space_id must not be null')
        _enforce_address_space_scope(user, fields['address_space_id'], tenant_id, 'update')
    expected_revision = fields.pop('expected_revision')
    return _routing_context_response(_call_idempotent_write(
        update_device_routing_context, context_id,
        expected_revision=expected_revision, security_tenant_id=tenant_id,
        address_space_id=fields.get('address_space_id'), local_context_name=fields.get('local_context_name'),
        status=fields.get('status'), update_local_context_name='local_context_name' in fields,
        update_status='status' in fields, user=user, not_found='Routing-context mapping not found',
    ))

@router.post('/ipam/address-spaces', status_code=201)
def api_create_address_space(body: AddressSpaceCreate, user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    enforce_resource_scope(user, 'prefix', 'create', tenant_id=tenant_id)
    result = _call_409(create_address_space, **body.model_dump(), security_tenant_id=tenant_id)
    log_audit_event(
        event_type='ipam.address_space.create', category='ipam', severity='info', status='success',
        summary=f"Created {body.kind} IPAM address space {body.name}",
        actor_username=user.get('username'), actor_role=user.get('role'),
        target_type='ipam_address_space', target_id=result['id'], target_name=result['name'],
        details={'kind': result['kind'], 'vrf_id': result.get('vrf_id')},
    )
    return result

@router.get('/ipam/subnets')
def api_list_subnets(
    site: str = 'all', status: str = 'all', q: str = '', family: str = 'all',
    classification: str = Query('all', pattern='^(all|auto|manual|unclassified|mixed|conflict|reuse|stale)$'),
    page: int | None = None, page_size: int = 20,
    include_metrics: bool = Query(True, description='Set false for selector lists: skips per-prefix capacity, active-endpoint and purpose-suggestion work'),
    user=require_permission('prefix', 'view'),
):
    return list_subnets(site=site, status=status, q=q, family=family, classification=classification, page=page, page_size=page_size, allowed_prefix_ids=_authorized_ipam_prefix_ids(user, 'view'), include_metrics=include_metrics)

@router.get('/ipam/prefixes/interface-candidates')
def api_preview_interface_prefixes(
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
    status: str = Query('all', pattern='^(all|to_create|existing|scope_pending|global_default)$'),
    q: str = Query('', max_length=120), user=require_permission('prefix', 'view'),
):
    args = {'page': page, 'page_size': page_size, 'status': status, 'visible_scopes': _ipam_current_visible_scopes(user, resource_type='prefix', action='view')}
    if isinstance(q, str) and q.strip():
        args['q'] = q
    return preview_interface_prefixes(**args)

@router.post('/ipam/prefixes/interface-import-preview')
def api_preview_interface_prefix_import(body: InterfacePrefixImportPreviewRequest, user=require_permission('prefix', 'create')):
    for cid, sid in body.address_space_overrides.items():
        if not str(cid or '').strip() or not str(sid or '').strip():
            raise HTTPException(status_code=422, detail='地址空间覆盖必须填写候选 ID 和地址空间 ID')
    allowed_scopes = _ipam_current_visible_scopes(user, resource_type='prefix', action='create')
    result = _call_409(preview_interface_prefix_import, body.candidate_ids, address_space_overrides=body.address_space_overrides, allowed_scopes=allowed_scopes, lookup_404=True, value_status=422)
    for group in result.get('groups', []):
        if space_id := str(group.get('address_space_id') or ''):
            _enforce_address_space_scope(user, space_id, str(group.get('tenant_id') or ''), 'create')
    return result

@router.get('/ipam/prefixes/classification-summary')
def api_prefix_classification_summary(
    site: str = 'all', status: str = 'all', q: str = '',
    family: str = Query('all', pattern='^(all|ipv4|ipv6)$'), user=require_permission('prefix', 'view'),
):
    return get_prefix_classification_summary(site=site, status=status, q=q, family=family, allowed_prefix_ids=_authorized_ipam_prefix_ids(user, 'view'))

@router.post('/ipam/prefixes/generate-from-interfaces')
def api_generate_interface_prefixes(
    body: InterfacePrefixGenerateRequest,
    idempotency_key: str | None = Header(None, alias='Idempotency-Key'),
    user=require_permission('prefix', 'create'),
):
    if body.all_pending and body.candidate_ids is not None:
        raise HTTPException(status_code=422, detail='candidate_ids 与 all_pending 不能同时提供')
    if not body.all_pending and not body.candidate_ids:
        raise HTTPException(status_code=422, detail='请提供非空 candidate_ids，或显式设置 all_pending=true')
    allowed_scopes = _ipam_current_visible_scopes(user, resource_type='prefix', action='create')
    preview = preview_interface_prefixes(page=1, page_size=100, status='all', visible_scopes=allowed_scopes)
    visible = list(preview.get('candidates', []))
    for page_num in range(2, int(preview.get('total_pages') or 1) + 1):
        visible.extend(preview_interface_prefixes(page=page_num, page_size=100, status='all', visible_scopes=allowed_scopes).get('candidates', []))
    by_id = {str(item.get('candidate_id') or ''): item for item in visible}
    selected = {k for k, v in by_id.items() if v.get('status') == 'to_create'} if body.all_pending else {str(v).strip() for v in (body.candidate_ids or []) if str(v).strip()}
    if not body.all_pending:
        if not selected.issubset(by_id):
            raise HTTPException(status_code=404, detail='候选不存在或无权访问，请刷新预览')
        if (set(body.address_space_overrides) | set(body.vrf_overrides)) - selected:
            raise HTTPException(status_code=422, detail='归属覆盖只能用于本次选择的候选')
    checked_spaces: set[tuple[str, str]] = set()
    for cid in selected:
        cand = by_id.get(cid)
        target_space = str(body.address_space_overrides.get(cid) or (cand or {}).get('address_space_id') or '').strip()
        if target_space and cand:
            space_key = (target_space, str(cand.get('tenant_id') or ''))
            if space_key not in checked_spaces:
                checked_spaces.add(space_key)
                _enforce_address_space_scope(user, space_key[0], space_key[1], 'create')
    return _call_idempotent_write(
        generate_interface_prefixes, **body.model_dump(),
        allowed_scopes=allowed_scopes, user=user, idempotency_key=idempotency_key or '',
        idempotency_tenant_id=tenant_id_for_write(user=user),
    )

@router.post('/ipam/subnets', status_code=201)
def api_create_subnet(body: PrefixCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    enforce_resource_scope(user, 'prefix', 'create', tenant_id=tenant_id, site_id=body.site_id)
    if body.address_space_id:
        _enforce_address_space_scope(user, body.address_space_id, tenant_id, 'create')
    return _call_idempotent_write(create_subnet, **{**body.model_dump(), 'tenant_id': tenant_id}, user=user, idempotency_key=idempotency_key or '')
def _prefix_space_preview(subnet_id: str, address_space_id: str, user: dict, preview_fn):
    scope = _prefix_scope(subnet_id)
    enforce_resource_scope(user, 'prefix', 'view', **scope)
    tenant_id = str(scope.get('tenant_id') or '')
    _enforce_address_space_scope(user, address_space_id, tenant_id, 'view')
    result = preview_fn(subnet_id, address_space_id=address_space_id, security_tenant_id=tenant_id)
    if not result:
        raise HTTPException(status_code=404, detail='Prefix not found')
    return result
def _hierarchy_scope_key(row: dict) -> tuple:
    if (sid := str(row.get('address_space_id') or '').strip()):
        return ('space', sid)
    return ('legacy', str(row.get('tenant_id') or 'tenant-default'), str(row.get('vrf_id') or ''), str(row.get('site_id') or ''))
def _prefix_space_mutate(subnet_id: str, body, user: dict, mutate_fn):
    with _db() as conn:
        old_row = conn.execute('SELECT tenant_id, site_id, vrf_id, address_space_id FROM prefixes WHERE id = ?', (subnet_id,)).fetchone()
        if not old_row:
            raise HTTPException(status_code=404, detail='Prefix not found')
        old_dict = dict(old_row)
        scope = {'tenant_id': old_dict['tenant_id'], 'site_id': old_dict['site_id']}
        enforce_resource_scope(user, 'prefix', 'update', conn=conn, **scope)
        tenant_id = str(scope.get('tenant_id') or '')
        _enforce_address_space_scope(user, body.address_space_id, tenant_id, 'update', conn=conn)
    result = _call_idempotent_write(mutate_fn, subnet_id, **body.model_dump(), security_tenant_id=tenant_id, user=user)
    scope_keys = {_hierarchy_scope_key(old_dict), ('space', str(body.address_space_id or '').strip())}
    rebuild_prefixes_hierarchy(scope_keys={sk for sk in scope_keys if sk != ('space', '')})
    return result
def _batch_prefix_scopes(prefix_ids: list[str], *, conn=None) -> list[dict]:
    if not prefix_ids:
        return []
    sql = 'SELECT id, tenant_id, site_id, vrf_id, address_space_id FROM prefixes WHERE id = ANY(?)'
    if conn is not None:
        rows = {str(r['id']): dict(r) for r in conn.execute(sql, (list(prefix_ids),)).fetchall()}
    else:
        with _db() as db_conn:
            rows = {str(r['id']): dict(r) for r in db_conn.execute(sql, (list(prefix_ids),)).fetchall()}
    ordered = []
    for prefix_id in prefix_ids:
        row = rows.get(str(prefix_id))
        if row is None:
            raise HTTPException(status_code=404, detail='Prefix not found')
        ordered.append(row)
    return ordered
def _validate_batch_prefix_scopes(user: dict, prefix_ids: list[str], address_space_id: str, action: str) -> tuple[str, set[tuple]]:
    batch_tenants: set[str] = set()
    first_tenant = ''
    old_scope_keys: set[tuple] = set()
    with _db() as conn:
        for idx, row in enumerate(_batch_prefix_scopes(prefix_ids, conn=conn)):
            enforce_resource_scope(user, 'prefix', action, conn=conn, tenant_id=row['tenant_id'], site_id=row['site_id'])
            tid = str(row.get('tenant_id') or '')
            if idx == 0:
                first_tenant = tid
            batch_tenants.add(tid or 'tenant-default')
            old_scope_keys.add(_hierarchy_scope_key(row))
        if len(batch_tenants) > 1:
            raise HTTPException(status_code=409, detail='All Prefixes in a batch must belong to the same security tenant')
        _enforce_address_space_scope(user, address_space_id, first_tenant, action, conn=conn)
    if (norm_space := str(address_space_id or '').strip()):
        old_scope_keys.add(('space', norm_space))
    return first_tenant, old_scope_keys

@router.get('/ipam/subnets/{subnet_id}/address-space-preview')
def api_preview_prefix_address_space(subnet_id: str, address_space_id: str = Query(..., min_length=1), user=require_permission('prefix', 'view')):
    return _prefix_space_preview(subnet_id, address_space_id, user, preview_prefix_address_space)

@router.post('/ipam/subnets/{subnet_id}/resolve-address-space')
def api_resolve_prefix_address_space(subnet_id: str, body: ResolvePrefixAddressSpaceRequest, user=require_permission('prefix', 'update')):
    return _prefix_space_mutate(subnet_id, body, user, resolve_prefix_address_space)

@router.get('/ipam/subnets/{subnet_id}/address-space-move-preview')
def api_preview_prefix_address_space_move(subnet_id: str, address_space_id: str = Query(..., min_length=1), user=require_permission('prefix', 'view')):
    return _prefix_space_preview(subnet_id, address_space_id, user, preview_prefix_address_space_move)

@router.post('/ipam/subnets/{subnet_id}/move-address-space')
def api_move_prefix_address_space(subnet_id: str, body: MovePrefixAddressSpaceRequest, user=require_permission('prefix', 'update')):
    return _prefix_space_mutate(subnet_id, body, user, move_prefix_address_space)

@router.post('/ipam/subnets/address-space-batch-preview')
def api_preview_prefix_address_space_batch(body: PrefixAddressSpaceBatchPreviewRequest, user=require_permission('prefix', 'view')):
    tenant_id, _ = _validate_batch_prefix_scopes(user, body.ids, body.address_space_id, 'view')
    return _call_409(preview_prefix_address_space_batch, body.ids, address_space_id=body.address_space_id, security_tenant_id=tenant_id)

@router.post('/ipam/subnets/address-space-batch-resolve')
def api_resolve_prefix_address_space_batch(body: ResolvePrefixAddressSpaceBatchRequest, user=require_permission('prefix', 'update')):
    tenant_id, scope_keys = _validate_batch_prefix_scopes(user, [i.prefix_id for i in body.items], body.address_space_id, 'update')
    result = _call_idempotent_write(
        resolve_prefix_address_space_batch, [i.model_dump() for i in body.items],
        address_space_id=body.address_space_id, expected_target_revision=body.expected_target_revision,
        confirmed=body.confirmed, security_tenant_id=tenant_id, user=user,
    )
    rebuild_prefixes_hierarchy(scope_keys=scope_keys)
    return result

@router.put('/ipam/subnets/{subnet_id}')
def api_update_subnet(subnet_id: str, body: PrefixUpdate, user=require_permission('prefix', 'update')):
    scope = _prefix_scope(subnet_id)
    enforce_resource_scope(user, 'prefix', 'update', **scope)
    fields = body.model_dump(exclude_unset=True)
    fields.pop('tenant_id', None)
    if 'site_id' in fields and str(fields['site_id'] or '') != str(scope.get('site_id') or ''):
        enforce_resource_scope(user, 'prefix', 'update', tenant_id=scope.get('tenant_id'), site_id=fields['site_id'] or None)
    _call_idempotent_write(update_subnet, subnet_id, user=user, not_found='Prefix not found', **fields)
    return {'ok': True}

@router.get('/ipam/subnets/{subnet_id}/delete-preview')
def api_preview_delete_subnet(subnet_id: str, user=require_permission('prefix', 'view')):
    enforce_resource_scope(user, 'prefix', 'view', **_prefix_scope(subnet_id))
    preview = preview_delete_subnet(subnet_id)
    if not preview:
        raise HTTPException(status_code=404, detail='Prefix not found')
    return preview

@router.get('/ipam/audit/scope-integrity')
def api_audit_ipam_scope_integrity(user=require_permission('prefix', 'view')):
    return audit_ipam_scope_integrity(allowed_prefix_ids=_authorized_ipam_prefix_ids(user, 'view') if isinstance(user, dict) else None)

@router.post('/ipam/subnets/batch-delete-preview')
def api_preview_batch_delete_subnets(body: BatchPrefixDeletePreviewRequest, user=require_permission('prefix', 'view')):
    with _db() as conn:
        for row in _batch_prefix_scopes(body.ids, conn=conn):
            enforce_resource_scope(user, 'prefix', 'view', conn=conn, tenant_id=row['tenant_id'], site_id=row['site_id'])
    return _call_409(preview_delete_subnets, body.ids, lookup_404=True)

@router.delete('/ipam/subnets/{subnet_id}')
def api_delete_subnet(subnet_id: str, expected_revision: int = Query(..., ge=1), force_delete_active_ips: bool = Query(False), user=require_permission('prefix', 'delete')):
    rev = _normalize_expected_revision(expected_revision)
    enforce_resource_scope(user, 'prefix', 'delete', **_prefix_scope(subnet_id))
    _call_idempotent_write(delete_subnet, subnet_id, expected_revision=rev, force_delete_active_ips=force_delete_active_ips, user=user, not_found='Prefix not found')
    return {'ok': True}

@router.post('/ipam/subnets/batch-delete')
def api_batch_delete_subnets(body: BatchPrefixDeleteRequest, user=require_permission('prefix', 'delete')):
    with _db() as conn:
        for row in _batch_prefix_scopes(body.ids, conn=conn):
            enforce_resource_scope(user, 'prefix', 'delete', conn=conn, tenant_id=row['tenant_id'], site_id=row['site_id'])
    result = _call_409(delete_subnets, body.ids, expected_revisions=body.expected_revisions, force_delete_active_ips=body.force_delete_active_ips, audit_context=_ipam_audit_context(user), lookup_404=True)
    return {'ok': True, 'deleted': result['deleted'], 'failed': 0}

@router.post('/ipam/subnets/batch-update-network-type')
def api_batch_update_subnet_network_type(body: BatchPrefixNetworkTypeUpdate, user=require_permission('prefix', 'update')):
    if set(body.expected_revisions) != set(body.ids):
        raise HTTPException(status_code=422, detail='expected_revisions must include every selected Prefix')
    validate_scope = lambda row: enforce_resource_scope(user, 'prefix', 'update', tenant_id=row.get('tenant_id') or DEFAULT_TENANT_ID, site_id=row.get('site_id') or None)
    return _call_409(
        batch_update_subnet_network_type, body.ids, body.network_type, expected_revisions=body.expected_revisions,
        scope_validator=validate_scope, audit_context=_ipam_audit_context(user),
        lookup_404=True, value_status_fn=lambda exc: 409 if _is_stale_revision_error(exc) else 422,
    )

@router.get('/ipam/prefixes/gateway-candidates')
def api_prefix_gateway_candidates(
    prefix: str = Query(..., min_length=3, max_length=80),
    site_id: str | None = Query(None, min_length=1, max_length=128),
    gateway_ip: str | None = Query(None, max_length=128),
    address_space_id: str | None = Query(None, min_length=1, max_length=200),
    user=require_role('Viewer'),
):
    tenant_id = tenant_id_for_write(user=user)
    if site_id:
        enforce_resource_scope(user, 'prefix', 'view', tenant_id=tenant_id, site_id=site_id)
    if address_space_id:
        _enforce_address_space_scope(user, address_space_id, tenant_id, 'view')
    return _call_409(get_prefix_gateway_candidates, prefix=prefix, site_id=site_id, tenant_id=tenant_id, gateway_ip=gateway_ip, address_space_id=address_space_id, value_status=422)

@router.get('/ipam/addresses')
def api_list_ip_inventory(
    site_id: str = 'all', prefix_id: str = '', vrf: str = 'all', q: str = '', status: str = 'all',
    device_type: str = 'all', purpose: str = 'all', page: int = 1, page_size: int = 20,
    registered_only: bool = Query(False, description='Return only persisted IPAM address records'),
    include_pending: bool = False,
    _user=require_permission('ip_address', 'view'),
):
    result = list_ip_inventory(include_pending=include_pending, site_id=site_id, prefix_id=prefix_id, vrf=vrf, q=q, status=status, device_type=device_type, purpose=purpose, page=page, page_size=page_size, registered_only=registered_only, visible_scopes=_ipam_current_visible_scopes(_user, resource_type='ip_address', action='view') if isinstance(_user, dict) else None)
    if isinstance(_user, dict):
        attach_ipam_asset_matches(result['items'], _user)
    return result

@router.get('/ipam/devices/{device_id}/interfaces')
def api_list_ipam_device_interfaces(device_id: str, include_virtual: bool = Query(False), user=require_permission('ip_address', 'view')):
    from services.odf_service import _IFACE_VIRTUAL_PREFIXES, _natural_sort_key
    clean_device_id = str(device_id or '').strip()
    if not clean_device_id:
        raise HTTPException(status_code=400, detail='device_id is required')
    with _db() as conn:
        dev_row = conn.execute(
            """SELECT d.id, COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS tenant_id,
                      COALESCE(NULLIF(s.id, ''), NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id
                 FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                 LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?""",
            (clean_device_id,),
        ).fetchone()
        if not dev_row:
            raise HTTPException(status_code=404, detail='Device not found')
        enforce_resource_scope(user, 'ip_address', 'view', tenant_id=str(dev_row['tenant_id'] or 'tenant-default'), site_id=str(dev_row['site_id'] or ''))
        iface_rows = conn.execute("SELECT id, interface_name, admin_status, oper_status, speed, description, interface_type FROM interfaces WHERE device_id = ?", (clean_device_id,)).fetchall()
        bound_rows = conn.execute("SELECT interface_id, interface_name, address FROM ip_addresses WHERE device_id = ? AND COALESCE(status, 'active') NOT IN ('released', 'available')", (clean_device_id,)).fetchall()
    bound_by_id: dict[str, list[str]] = {}
    bound_by_name: dict[str, list[str]] = {}
    for br in bound_rows:
        if ip_val := str(br['address'] or '').strip():
            if bid := str(br['interface_id'] or '').strip():
                bound_by_id.setdefault(bid, []).append(ip_val)
            if bname := str(br['interface_name'] or '').strip().lower():
                bound_by_name.setdefault(bname, []).append(ip_val)
    virtual_types = {'loopback', 'svi', 'tunnel', 'virtual', 'lag', 'bridge'}
    items = []
    for row in iface_rows:
        r = dict(row)
        name = str(r.get('interface_name') or '').strip()
        if not name:
            continue
        low, itype = name.lower(), str(r.get('interface_type') or '').strip().lower()
        is_virtual = '.' in low or any(low.startswith(p) for p in _IFACE_VIRTUAL_PREFIXES) or itype in virtual_types
        if is_virtual and not include_virtual:
            continue
        iface_id = str(r.get('id') or '')
        items.append({
            'id': iface_id, 'interface_name': name, 'admin_status': str(r.get('admin_status') or ''),
            'oper_status': str(r.get('oper_status') or ''), 'speed': r.get('speed'),
            'description': str(r.get('description') or ''), 'interface_type': itype or 'physical',
            'is_virtual': is_virtual, 'bound_ips': sorted(set(bound_by_id.get(iface_id, []) + bound_by_name.get(low, []))),
        })
    items.sort(key=lambda it: (it['is_virtual'], _natural_sort_key(it['interface_name'])))
    return {'device_id': clean_device_id, 'include_virtual': include_virtual, 'total_interfaces': len(iface_rows), 'items': items}

@router.get('/ipam/department-suggestions')
def api_list_ipam_department_suggestions(q: str = Query('', max_length=64), limit: int = Query(30, ge=1, le=50), user=require_permission('ip_address', 'view')):
    visible_scopes = _ipam_current_visible_scopes(user, resource_type='ip_address', action='view')
    if visible_scopes is not None and not visible_scopes:
        return {'items': []}
    where_parts, params = ["ip.department <> ''"], []
    if visible_scopes is not None:
        where_parts.append("(COALESCE(NULLIF(p.tenant_id, ''), NULLIF(ip.tenant_id, ''), 'tenant-default') || E'\\x1f' || COALESCE(NULLIF(p.site_id, ''), NULLIF(ip.site_id, ''), '')) = ANY(?)")
        params.append([f"{t}\x1f{s}" for t, s in visible_scopes])
    if clean_q := str(q or '').strip():
        where_parts.append('ip.department ILIKE ?')
        params.append(f'{clean_q}%')
    with _db() as conn:
        rows = conn.execute(f"SELECT ip.department FROM ip_addresses ip LEFT JOIN prefixes p ON p.id = ip.subnet_id WHERE {' AND '.join(where_parts)} GROUP BY ip.department ORDER BY ip.department LIMIT ?", tuple([*params, limit])).fetchall()
    return {'items': [str(r['department']) for r in rows if r['department']]}

@router.get('/ipam/addresses/{address_id}/detail')
def api_get_address_detail(address_id: str, _user=require_permission('ip_address', 'view')):
    if isinstance(_user, dict) and not authorize_resource(_user, 'ip_address', 'view', **_address_scope(address_id)):
        raise HTTPException(status_code=404, detail='Address not found')
    detail = get_address_detail(address_id, visible_scopes=_ipam_current_visible_scopes(_user, resource_type='ip_address', action='view') if isinstance(_user, dict) else None)
    if not detail:
        raise HTTPException(status_code=404, detail='Address not found')
    if isinstance(_user, dict):
        attach_ipam_asset_matches([detail['address']], _user)
    return detail

@router.get('/ipam/subnets/{subnet_id}/addresses')
def api_list_addresses(
    subnet_id: str, q: str = '', status: str = 'all', device_type: str = 'all', purpose: str = 'all',
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100), _user=require_permission('ip_address', 'view'),
):
    scope = _prefix_scope(subnet_id)
    if isinstance(_user, dict) and not authorize_resource(_user, 'ip_address', 'view', **scope):
        raise HTTPException(status_code=404, detail='Prefix not found')
    return list_addresses(subnet_id, q=q, status=status, device_type=device_type, purpose=purpose, page=page, page_size=page_size)

@router.post('/ipam/subnets/{subnet_id}/addresses', status_code=201)
def api_create_address(subnet_id: str, body: IPAddressCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('ip_address', 'create')):
    enforce_resource_scope(user, 'ip_address', 'create', **_prefix_scope(subnet_id))
    if body.pool_id:
        enforce_resource_scope(user, 'ip_address', 'create', **_pool_prefix_scope(body.pool_id))
    return _call_idempotent_write(create_address, subnet_id, **body.model_dump(), requested_by=user.get('username', ''), user=user, idempotency_key=idempotency_key or '')

@router.post('/ipam/subnets/{subnet_id}/allocate-next', status_code=201)
def api_allocate_next_address(subnet_id: str, body: AllocationRequest, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('ip_address', 'allocate')):
    return _allocate_or_reserve(subnet_id, body, idempotency_key, user, 'allocate', allocate_next_address)

@router.post('/ipam/subnets/{subnet_id}/reserve', status_code=201)
def api_reserve_address(subnet_id: str, body: ReservationRequest, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('ip_address', 'reserve')):
    return _allocate_or_reserve(subnet_id, body, idempotency_key, user, 'reserve', reserve_address, strip_status=True, blank_pool_none=True)

@router.put('/ipam/addresses/{address_id}')
def api_update_address(address_id: str, body: IPAddressUpdate, user=require_permission('ip_address', 'update')):
    return _update_scoped(address_id, body.model_dump(exclude_unset=True), user, _address_scope, 'ip_address', update_address, 'Address not found', target_scope_key='pool_id', target_scope_fn=_pool_prefix_scope)

@router.post('/ipam/addresses/batch-import')
def api_batch_import_addresses(request: Request, body: IPAddressBatchImportRequest, user=require_permission('ip_address', 'update')):
    if body.dry_run:
        request.state.skip_ipam_cache_invalidation = True
    from services.ipam_address_import_service import batch_import_addresses
    target_prefix_id = str(body.prefix_id or '').strip()
    if target_prefix_id:
        enforce_resource_scope(user, 'ip_address', 'update', **_prefix_scope(target_prefix_id))
    visible_scopes = _ipam_current_visible_scopes(user, resource_type='ip_address', action='view') if isinstance(user, dict) else None
    scope_checker = lambda action, tenant_id, site_id: bool(authorize_resource(user, 'ip_address', action, tenant_id=tenant_id, site_id=site_id or None))
    return _call_409(
        batch_import_addresses, [r.model_dump(exclude_unset=True) for r in body.rows],
        prefix_id=target_prefix_id, create_missing=body.create_missing, dry_run=body.dry_run,
        requested_by=str(user.get('username') or '') if isinstance(user, dict) else '',
        scope_checker=scope_checker, visible_scopes=visible_scopes, audit_context=_ipam_audit_context(user),
        lookup_404=True, value_status=422,
    )

@router.delete('/ipam/addresses/{address_id}')
def api_delete_address(address_id: str, expected_revision: int = Query(..., ge=1), user=require_permission('ip_address', 'delete')):
    return _delete_scoped(address_id, expected_revision, user, _address_scope, 'ip_address', delete_address, 'Address not found')

@router.post('/ipam/addresses/{address_id}/release')
def api_release_address(address_id: str, body: ReleaseRequest, user=require_permission('ip_address', 'release')):
    enforce_resource_scope(user, 'ip_address', 'release', **_address_scope(address_id))
    values = body.model_dump()
    _call_idempotent_write(release_address, address_id, released_by=values.get('released_by') or user.get('username', ''), expected_revision=values['expected_revision'], user=user, not_found='Address not found')
    return {'ok': True}

@router.get('/ipam/pools')
def api_list_pools(
    q: str = Query('', description='Search pool name, prefix or description'),
    status: str = Query('', description='Filter pool status'),
    prefix_id: str = Query('', description='Filter pools within a prefix'),
    management_mode: str = Query('', description='Filter pool management mode'),
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=require_permission('prefix', 'view'),
):
    prefix_val = prefix_id if isinstance(prefix_id, str) else ''
    if prefix_val:
        enforce_resource_scope(user, 'prefix', 'view', **_prefix_scope(prefix_val))
        allowed_prefix_ids = [prefix_val]
    else:
        allowed_prefix_ids = _authorized_ipam_prefix_ids(user, 'view')
    return list_pools(
        q=q if isinstance(q, str) else '', status=status if isinstance(status, str) else '',
        prefix_id=prefix_val, management_mode=management_mode if isinstance(management_mode, str) else '',
        page=page if isinstance(page, int) else None,
        page_size=page_size if isinstance(page_size, int) else 20, allowed_prefix_ids=allowed_prefix_ids,
    )

@router.post('/ipam/pools', status_code=201)
def api_create_pool(body: IPPoolCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    enforce_resource_scope(user, 'prefix', 'create', **_prefix_scope(body.prefix_id))
    return _call_idempotent_write(create_pool, **{**body.model_dump(), 'prefix_id': body.prefix_id or ''}, user=user, idempotency_key=idempotency_key or '')

@router.put('/ipam/pools/{pool_id}')
def api_update_pool(pool_id: str, body: IPPoolUpdate, user=require_permission('prefix', 'update')):
    return _update_scoped(pool_id, body.model_dump(exclude_none=True), user, _pool_prefix_scope, 'prefix', update_pool, 'IP Pool not found', target_scope_key='prefix_id', target_scope_fn=_prefix_scope)

@router.delete('/ipam/pools/{pool_id}')
def api_delete_pool(pool_id: str, expected_revision: int = Query(..., ge=1), user=require_permission('prefix', 'delete')):
    return _delete_scoped(pool_id, expected_revision, user, _pool_prefix_scope, 'prefix', delete_pool, 'IP Pool not found')

@router.get('/ipam/vips')
def api_list_vips(
    q: str = Query('', description='Search VIP address or description'),
    vip_type: str = Query('', description='Filter VIP type'),
    status: str = Query('', description='Filter VIP status'),
    prefix_id: str = Query('', description='Filter VIPs within a prefix'),
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=require_permission('prefix', 'view'),
):
    if prefix_id:
        enforce_resource_scope(user, 'prefix', 'view', **_prefix_scope(prefix_id))
    return list_vips(q=q, vip_type=vip_type, status=status, prefix_id=prefix_id, page=page, page_size=page_size, allowed_prefix_ids=_authorized_ipam_prefix_ids(user, 'view'), allowed_pending_tenant_ids=[] if prefix_id else _visible_pending_resource_tenants(user, 'ipam_vips'))

@router.post('/ipam/vips', status_code=201)
def api_create_vip(body: VIPCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    enforce_resource_scope(user, 'prefix', 'create', **_prefix_scope(body.prefix_id))
    return _call_idempotent_write(create_vip, **body.model_dump(), user=user, idempotency_key=idempotency_key or '')

@router.put('/ipam/vips/{vip_id}')
def api_update_vip(vip_id: str, body: VIPUpdate, user=require_permission('prefix', 'update')):
    return _update_scoped(vip_id, body.model_dump(exclude_none=True), user, _vip_scope, 'prefix', update_vip, 'VIP not found', target_scope_key='prefix_id', target_scope_fn=_prefix_scope)

@router.delete('/ipam/vips/{vip_id}')
def api_delete_vip(vip_id: str, expected_revision: int = Query(..., ge=1), user=require_permission('prefix', 'delete')):
    return _delete_scoped(vip_id, expected_revision, user, _vip_scope, 'prefix', delete_vip, 'VIP not found')

@router.get('/ipam/leases')
def api_list_leases(
    q: str = Query('', description='Search lease address, MAC or hostname'),
    state: str = Query('', description='Filter lease state'),
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=require_role("Viewer"),
):
    return list_leases(q=q, state=state, page=page, page_size=page_size, allowed_pool_ids=_authorized_ipam_pool_ids(user, 'view'), allowed_unscoped_tenant_ids=_visible_pending_resource_tenants(user, 'ipam_dhcp_leases'))

@router.post('/ipam/leases', status_code=201)
def api_create_lease(body: DHCPLeaseCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_role("Operator")):
    tenant_id = tenant_id_for_write(user=user)
    enforce_resource_scope(user, 'prefix', 'create', **(_pool_prefix_scope(body.pool_id) if body.pool_id else {'tenant_id': tenant_id}))
    return _call_idempotent_write(create_lease, **body.model_dump(), tenant_id=tenant_id, user=user, idempotency_key=idempotency_key or '')

@router.put('/ipam/leases/{lease_id}')
def api_update_lease(lease_id: str, body: DHCPLeaseUpdate, user=require_role("Operator")):
    return _update_scoped(lease_id, body.model_dump(exclude_unset=True), user, _lease_scope, 'prefix', update_lease, 'DHCP Lease not found', target_scope_key='pool_id', target_scope_fn=_pool_prefix_scope)

@router.delete('/ipam/leases/{lease_id}')
def api_delete_lease(lease_id: str, expected_revision: int = Query(..., ge=1), user=require_role("Administrator")):
    return _delete_scoped(lease_id, expected_revision, user, _lease_scope, 'prefix', delete_lease, 'DHCP Lease not found')

@router.get('/ipam/conflicts')
def api_detect_conflicts(_user=require_permission('prefix', 'view')):
    return detect_conflicts(_authorized_ipam_prefix_ids(_user, 'view') if isinstance(_user, dict) else None)

@router.get('/ipam/summary')
def api_ipam_summary(_user=require_permission('prefix', 'view')):
    return ipam_summary(_authorized_ipam_prefix_ids(_user, 'view') if isinstance(_user, dict) else None)

@router.get('/ipam/subnets/tree')
def api_get_subnets_tree(_user=require_permission('prefix', 'view')):
    return get_subnets_tree(_authorized_ipam_prefix_ids(_user, 'view') if isinstance(_user, dict) else None)

@router.get('/ipam/analytics')
def api_get_analytics(
    network_scope: Literal['business', 'all'] = Query('all', description='Utilization range: classified business prefixes or all prefixes.'),
    _user=require_permission('prefix', 'view'),
):
    return get_utilization_analytics(network_scope=network_scope, allowed_prefix_ids=_authorized_ipam_prefix_ids(_user, 'view') if isinstance(_user, dict) else None)

@router.get('/ipam/subnets/{subnet_id}/matrix-availability')
def api_matrix_availability(subnet_id: str, _user=require_permission('prefix', 'view')):
    if not authorize_resource(_user, 'prefix', 'view', **_prefix_scope(subnet_id)):
        raise HTTPException(status_code=404, detail='Prefix not found')
    _enforce_prefix_address_space_read_scope(_user, subnet_id)
    return _call_409(get_matrix_availability, subnet_id)

@router.get('/ipam/subnets/{subnet_id}/next-available-ip')
def api_next_available_ip(subnet_id: str, pool_id: str = Query('', description='Optional static pool that bounds the candidate'), _user=require_permission('prefix', 'view')):
    normalized_pool_id = pool_id if isinstance(pool_id, str) else ''
    if isinstance(_user, dict):
        subnet_scope = _prefix_scope(subnet_id)
        if not authorize_resource(_user, 'prefix', 'view', **subnet_scope):
            raise HTTPException(status_code=404, detail='Prefix not found')
        _enforce_prefix_address_space_read_scope(_user, subnet_id)
        if normalized_pool_id:
            pool_scope = _pool_prefix_scope(normalized_pool_id)
            enforce_resource_scope(_user, 'prefix', 'view', **subnet_scope)
            enforce_resource_scope(_user, 'prefix', 'view', **pool_scope)
    elif normalized_pool_id:
        _pool_prefix_scope(normalized_pool_id)
    details = _call_409(get_next_available_ip_details, subnet_id, pool_id=normalized_pool_id or None)
    if not (ip := details.get('next_available_ip')):
        raise HTTPException(status_code=404, detail="No available IP addresses in this subnet")
    return {"subnet_id": subnet_id, "next_available_ip": ip, "pending_discovery_count": int(details.get('pending_discovery_count') or 0)}

@router.get('/ipam/subnets/{subnet_id}/next-available-prefix')
def api_next_available_prefix(subnet_id: str, prefix_len: int = Query(..., ge=1, le=128), _user=require_permission('prefix', 'view')):
    if isinstance(_user, dict):
        if not authorize_resource(_user, 'prefix', 'view', **_prefix_scope(subnet_id)):
            raise HTTPException(status_code=404, detail='Prefix not found')
        _enforce_prefix_address_space_read_scope(_user, subnet_id)
    if not (prefix := get_next_available_prefix(subnet_id, prefix_len)):
        raise HTTPException(status_code=404, detail="No available child prefixes found")
    return {"parent_subnet_id": subnet_id, "next_available_prefix": prefix}

@router.get('/ipam/reconciliation')
def api_ipam_reconciliation(
    active_tab: str = Query('', description='Current reconciliation result tab'),
    q: str = Query('', description='Search reconciliation findings'),
    page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=require_permission('ip_address', 'view'),
):
    return get_ipam_reconciliation(active_tab=active_tab, q=q, page=page, page_size=page_size, visible_scopes=_ipam_current_visible_scopes(user))

@router.get('/ipam/endpoints')
def api_list_discovered_endpoints(
    site_id: str = Query('', description='Filter by authorized site'),
    vrf_id: str = Query('', description='Filter by evidenced VRF; use __unknown__ for unresolved scope'),
    device_id: str = Query('', description='Filter by a source device'),
    q: str = Query('', description='Search IP, MAC, site, VLAN, device, or port'),
    kind: str = Query('all', pattern='^(ip|mac|all)$'),
    evidence_status: str = Query('', pattern='^(|recent|stale|scope_pending|conflict|unknown)$'),
    registration_status: str = Query('', pattern='^(|registered|unregistered|scope_pending)$'),
    network_scope: str = Query('all', pattern='^(all|business_vlan)$', description='Restrict discovered endpoints to active business VLAN prefixes'),
    endpoint_class: str = Query('all', pattern='^(all|terminal|infrastructure|access_host|candidate)$'),
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=require_permission('ip_address', 'view'),
):
    visible_scopes = _ipam_current_visible_scopes(user)
    if site_id and visible_scopes is not None and not any(site == site_id for _tenant, site in visible_scopes):
        raise HTTPException(status_code=404, detail='Discovery evidence not found')
    return list_current_discovered_endpoints(
        site_id=site_id, vrf_id=vrf_id, device_id=device_id, q=q, kind=kind,
        evidence_status=evidence_status, registration_status=registration_status,
        network_scope=network_scope, endpoint_class=endpoint_class,
        page=page, page_size=page_size, visible_scopes=visible_scopes,
    )

@router.get('/ipam/endpoints/{observation_id}')
def api_get_discovered_endpoint(observation_id: str, user=require_permission('ip_address', 'view')):
    visible_scopes = _ipam_current_visible_scopes(user)
    item = get_current_discovered_endpoint(observation_id, visible_scopes=visible_scopes)
    if item is None or (visible_scopes is not None and (str(item.get('tenant_id') or ''), str(item.get('site_id') or '')) not in visible_scopes):
        raise HTTPException(status_code=404, detail='Discovery evidence not found')
    return item

@router.post('/ipam/reconciliation/register')
def api_register_discovered_observation(body: IPAMDiscoveryRegistrationRequest, user=require_permission('ip_address', 'create')):
    return _reconcile_action(
        body, user, id_key='subnet_id', scope_fn=_prefix_scope, action='create',
        tenant_err='Subnet tenant does not match the authorized tenant',
        confirm_err='scope_confirmation_required', fn=register_current_endpoint_observation,
        extra={'requested_by': str(user.get('username') or '')},
    )

@router.post('/ipam/reconciliation/calibrate')
def api_calibrate_discovered_mac(body: IPAMDiscoveryMACCalibrationRequest, user=require_permission('ip_address', 'update')):
    return _reconcile_action(
        body, user, id_key='ipam_address_id', scope_fn=_address_scope, action='update',
        tenant_err='IPAM address tenant does not match the authorized tenant',
        confirm_err='mac_calibration_confirmation_required', fn=calibrate_current_endpoint_mac, extra={},
    )
def _fhrp_group_scope_for_api(group_id: str, user: dict, action: str, *, allow_missing_for_replay: bool = False) -> tuple[dict | None, str]:
    scope = get_fhrp_group_scope(group_id)
    if not scope:
        if allow_missing_for_replay:
            return None, tenant_id_for_write(user=user)
        raise HTTPException(status_code=404, detail='FHRP group not found')
    tenant_id = str(scope.get('security_tenant_id') or DEFAULT_TENANT_ID)
    requested_tenant = tenant_scope_for_user(user)
    if (requested_tenant is not None and requested_tenant != tenant_id) or str(scope.get('_address_space_tenant_id') or '') != tenant_id:
        raise HTTPException(status_code=404, detail='FHRP group not found')
    _enforce_address_space_scope(user, str(scope.get('address_space_id') or ''), tenant_id, action)
    return scope, tenant_id
def _fhrp_group_list_item(group: dict) -> dict:
    return {
        **{f: group[f] for f in _FHRP_GROUP_FIELDS},
        'security_tenant_id': str(group.get('security_tenant_id') or DEFAULT_TENANT_ID),
        'address_family': int(group['address_family']), 'revision': int(group['revision']),
        'created_at': str(group['created_at']), 'updated_at': str(group['updated_at']),
    }
def _fhrp_group_response(group: dict, user: dict) -> dict:
    tenant_id = str(group.get('security_tenant_id') or DEFAULT_TENANT_ID)
    members = [
        {f: str(m[f]) if f in {'created_at', 'updated_at'} else m[f] for f in _FHRP_MEMBER_FIELDS}
        for m in group.get('members', [])
        if str(m.get('_member_tenant_id') or '') == tenant_id and authorize_resource(user, 'prefix', 'view', tenant_id=tenant_id, site_id=m.get('_site_id'))
    ]
    vips = [
        {**{f: v[f] for f in _FHRP_VIP_FIELDS}, 'linked_at': str(v['linked_at'])}
        for v in group.get('vips', [])
        if str(v.get('tenant_id') or '') == tenant_id and str(v.get('address_space_id') or '') == str(group.get('address_space_id') or '') and authorize_resource(user, 'prefix', 'view', tenant_id=tenant_id, site_id=v.get('_site_id'))
    ]
    return {**_fhrp_group_list_item(group), 'members': members, 'vips': vips}
def _check_fhrp_vip_scope(group_id: str, vip_id: str, user: dict, action: str, mismatch_status: int, mismatch_detail: str) -> str:
    scope, tenant_id = _fhrp_group_scope_for_api(group_id, user, action)
    vip_scope = get_fhrp_vip_scope(vip_id)
    if not vip_scope or str(vip_scope.get('tenant_id') or '') != tenant_id:
        raise HTTPException(status_code=404, detail='VIP not found in this security tenant')
    if str(vip_scope.get('address_space_id') or '') != str(scope['address_space_id']):
        raise HTTPException(status_code=mismatch_status, detail=mismatch_detail)
    _enforce_address_space_scope(user, str(vip_scope['address_space_id']), tenant_id, action)
    enforce_resource_scope(user, 'prefix', action, tenant_id=tenant_id, site_id=vip_scope.get('site_id'))
    return tenant_id

@router.get('/ipam/fhrp/groups', response_model=IPAMFHRPGroupListResponse)
def api_list_fhrp_groups(q: str = Query('', max_length=200), address_space_id: str | None = Query(None), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=require_permission('prefix', 'view')):
    norm_space = address_space_id.strip() if isinstance(address_space_id, str) and address_space_id.strip() else None
    tenant_scope = tenant_scope_for_user(user)
    checked_spaces: dict[tuple[str, str], bool] = {}
    with _db() as conn:
        allowed_spaces = []
        for s in list_address_spaces(security_tenant_id=tenant_scope, include_inactive=True):
            sid = str(s.get('id') or '')
            if norm_space and norm_space != sid:
                continue
            sp_key = (sid, str(s.get('security_tenant_id') or DEFAULT_TENANT_ID))
            if sp_key not in checked_spaces:
                checked_spaces[sp_key] = _address_space_scope_allowed(user, sp_key[0], sp_key[1], 'view', conn=conn)
            if checked_spaces[sp_key]:
                allowed_spaces.append(sid)
    res = list_fhrp_groups(
        security_tenant_id=tenant_scope, address_space_id=norm_space, allowed_address_space_ids=allowed_spaces,
        q=q.strip() if isinstance(q, str) else '',
        page=page if isinstance(page, int) and not isinstance(page, bool) else 1,
        page_size=page_size if isinstance(page_size, int) and not isinstance(page_size, bool) else 20,
    )
    return {**res, 'items': [_fhrp_group_list_item(g) for g in res['items']]}

@router.get('/ipam/fhrp/groups/{group_id}', response_model=IPAMFHRPGroupResponse)
def api_get_fhrp_group(group_id: str, user=require_permission('prefix', 'view')):
    _fhrp_group_scope_for_api(group_id, user, 'view')
    if not (group := get_fhrp_group(group_id)):
        raise HTTPException(status_code=404, detail='FHRP group not found')
    return _fhrp_group_response(group, user)

@router.post('/ipam/fhrp/groups', status_code=201, response_model=IPAMFHRPGroupResponse)
def api_create_fhrp_group(body: IPAMFHRPGroupCreate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    _enforce_address_space_scope(user, body.address_space_id, tenant_id, 'create')
    return _fhrp_group_response(_call_idempotent_write(create_fhrp_group, **body.model_dump(), security_tenant_id=tenant_id, user=user, idempotency_key=idempotency_key or ''), user)

@router.put('/ipam/fhrp/groups/{group_id}', response_model=IPAMFHRPGroupResponse)
def api_update_fhrp_group(group_id: str, body: IPAMFHRPGroupUpdate, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'update')):
    _, tenant_id = _fhrp_group_scope_for_api(group_id, user, 'update', allow_missing_for_replay=True)
    fields = body.model_dump(exclude={'expected_revision'}, exclude_unset=True, exclude_none=True)
    return _fhrp_group_response(_call_idempotent_write(update_fhrp_group, group_id, security_tenant_id=tenant_id, expected_revision=body.expected_revision, user=user, idempotency_key=idempotency_key or '', not_found='FHRP group not found', **fields), user)

@router.delete('/ipam/fhrp/groups/{group_id}')
def api_delete_fhrp_group(group_id: str, expected_revision: int = Query(..., ge=1), idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'delete')):
    rev = _normalize_expected_revision(expected_revision)
    _, tenant_id = _fhrp_group_scope_for_api(group_id, user, 'delete', allow_missing_for_replay=True)
    return _call_idempotent_write(delete_fhrp_group, group_id, security_tenant_id=tenant_id, expected_revision=rev, user=user, idempotency_key=idempotency_key or '', not_found='FHRP group not found')

@router.post('/ipam/fhrp/groups/{group_id}/members', status_code=201)
def api_add_fhrp_group_member(group_id: str, body: IPAMFHRPGroupMemberAdd, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    _, tenant_id = _fhrp_group_scope_for_api(group_id, user, 'create')
    device_scope = get_fhrp_device_scope(body.device_id)
    if not device_scope or str(device_scope['tenant_id'] or '') != tenant_id:
        raise HTTPException(status_code=404, detail='Device not found in this security tenant')
    enforce_resource_scope(user, 'prefix', 'create', tenant_id=tenant_id, site_id=device_scope.get('site_id'))
    return _call_idempotent_write(add_fhrp_group_member, group_id, **body.model_dump(), security_tenant_id=tenant_id, user=user, idempotency_key=idempotency_key or '', not_found='FHRP group not found')

@router.delete('/ipam/fhrp/groups/{group_id}/members/{member_id}')
def api_remove_fhrp_group_member(group_id: str, member_id: str, expected_revision: int = Query(..., ge=1), idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'delete')):
    rev = _normalize_expected_revision(expected_revision)
    _, tenant_id = _fhrp_group_scope_for_api(group_id, user, 'delete')
    if member_scope := get_fhrp_member_scope(member_id):
        if any(str(member_scope.get(k) or '') != val for k, val in (('group_id', group_id), ('security_tenant_id', tenant_id), ('device_tenant_id', tenant_id))):
            raise HTTPException(status_code=404, detail='FHRP member not found')
        enforce_resource_scope(user, 'prefix', 'delete', tenant_id=tenant_id, site_id=member_scope.get('site_id'))
    return _call_idempotent_write(remove_fhrp_group_member, group_id, member_id, security_tenant_id=tenant_id, expected_revision=rev, user=user, idempotency_key=idempotency_key or '', not_found='FHRP member not found')

@router.post('/ipam/fhrp/groups/{group_id}/vips', status_code=201)
def api_attach_fhrp_group_vip(group_id: str, body: IPAMFHRPVIPAttach, idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'create')):
    tenant_id = _check_fhrp_vip_scope(group_id, body.vip_id, user, 'create', 409, 'VIP and FHRP group must use the same address space')
    return _call_idempotent_write(attach_fhrp_group_vip, group_id, **body.model_dump(), security_tenant_id=tenant_id, user=user, idempotency_key=idempotency_key or '', not_found='FHRP group not found')

@router.delete('/ipam/fhrp/groups/{group_id}/vips/{vip_id}')
def api_detach_fhrp_group_vip(group_id: str, vip_id: str, expected_revision: int = Query(..., ge=1), idempotency_key: str | None = Header(None, alias='Idempotency-Key'), user=require_permission('prefix', 'delete')):
    rev = _normalize_expected_revision(expected_revision)
    tenant_id = _check_fhrp_vip_scope(group_id, vip_id, user, 'delete', 404, 'VIP relationship not found')
    return _call_idempotent_write(detach_fhrp_group_vip, group_id, vip_id, security_tenant_id=tenant_id, expected_revision=rev, user=user, idempotency_key=idempotency_key or '', not_found='FHRP VIP relationship not found')

@router.get('/ipam/fhrp/groups/{group_id}/current')
def api_list_current_fhrp_group_observations(group_id: str, user=require_permission('prefix', 'view')):
    _fhrp_group_scope_for_api(group_id, user, 'view')
    if not (group := get_fhrp_group(group_id)):
        raise HTTPException(status_code=404, detail='FHRP group not found')
    visible_members = _fhrp_group_response(group, user)['members']
    device_names = {str(m['device_id']): str(m.get('device_name') or m['device_id']) for m in visible_members}
    device_ids, protocol = sorted(device_names), str(group.get('protocol') or '').strip().lower()
    if not device_ids or protocol not in {'hsrp', 'vrrp'}:
        return {'items': [], 'collection_states': []}
    member_ids = {(str(m['device_id']), str(m.get('normalized_interface_name') or '').strip().casefold()) for m in visible_members}
    with _db() as conn:
        projected = list_current_fhrp_observation_projection(conn, device_ids=device_ids, protocol=protocol)
        raw_states = get_current_fhrp_collection_states(conn, device_ids=device_ids, protocol=protocol)
        items, group_space = [], str(group.get('address_space_id') or '')
        checked_spaces: dict[tuple[str, str], bool] = {}
        for obs in projected:
            identity = (str(obs.get('source_device_id') or ''), str(obs.get('normalized_interface_name') or '').strip().casefold())
            if identity not in member_ids or str(obs.get('protocol') or '').lower() != protocol or str(obs.get('group_id') or '') != str(group.get('group_id') or '') or int(obs.get('address_family') or 0) != int(group.get('address_family') or 0):
                continue
            tenant_id = str(obs.get('tenant_id') or DEFAULT_TENANT_ID)
            if not authorize_resource(user, 'prefix', 'view', tenant_id=tenant_id, site_id=str(obs.get('site_id') or '') or None, conn=conn):
                continue
            current_space = str(obs.get('address_space_id') or '')
            status = 'scope_pending' if str(obs.get('scope_status') or 'scope_pending') != 'resolved' else ('resolved' if current_space == group_space else 'scope_mismatch')
            item = {**obs, 'group_scope_status': status}
            if status == 'scope_mismatch':
                sp_key = (current_space, tenant_id)
                if sp_key not in checked_spaces:
                    checked_spaces[sp_key] = _address_space_scope_allowed(user, current_space, tenant_id, 'view', conn=conn)
                if not checked_spaces[sp_key]:
                    item.update({'address_space_id': '', 'address_space_name': '', 'vrf_id': '', 'vrf_name': ''})
            items.append(item)
    int_keys = ('latest_attempt_generation', 'last_success_generation', 'current_row_count')
    str_keys = ('latest_status', 'last_attempt_at', 'last_completed_at', 'last_success_at', 'last_error_code')
    states = [
        {'device_id': (did := str(s.get('device_id') or '')), 'device_name': device_names[did], 'protocol': protocol, **{k: int(s.get(k) or 0) for k in int_keys}, **{k: str(s.get(k) or '') for k in str_keys}}
        for s in raw_states if str(s.get('device_id') or '') in device_names
    ]
    return {'items': items, 'collection_states': states}

class VLANGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    scope_type: str = Field(default='', max_length=32)
    scope_id: str = Field(default='', max_length=128)
    min_vid: int = Field(default=1, ge=1, le=4094)
    max_vid: int = Field(default=4094, ge=1, le=4094)
    description: str = Field(default='', max_length=500)

class RouteTargetCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=64)
    description: str = Field(default='', max_length=500)

class VRFRouteTargetsUpdate(BaseModel):
    import_target_ids: list[str] = Field(default_factory=list)
    export_target_ids: list[str] = Field(default_factory=list)

class RIRCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    is_private: bool = False
    description: str = Field(default='', max_length=500)

class AggregateCreate(BaseModel):
    prefix: str = Field(..., min_length=3, max_length=64)
    rir_id: str = Field(..., min_length=1, max_length=128)
    date_added: str = Field(default='', max_length=32)
    description: str = Field(default='', max_length=500)

class ASNCreate(BaseModel):
    asn: int = Field(..., ge=1, le=4294967295)
    rir_id: str = Field(..., min_length=1, max_length=128)
    site_id: str | None = None
    description: str = Field(default='', max_length=500)

@router.get('/ipam/vlan-groups')
def api_list_vlan_groups(scope_id: str = Query(default=''), user=require_permission('prefix', 'view')):
    return {'items': list_vlan_groups(tenant_id=tenant_scope_for_user(user), scope_id=scope_id)}

@router.post('/ipam/vlan-groups', status_code=201)
def api_create_vlan_group(body: VLANGroupCreate, user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    if body.scope_type == 'site' and body.scope_id:
        enforce_resource_scope(user, 'prefix', 'create', tenant_id=tenant_id, site_id=body.scope_id)
    return _call_409(create_vlan_group, **body.model_dump(), tenant_id=tenant_id)

@router.post('/ipam/vlan-groups/{group_id}/vlans/{vlan_pk}')
def api_assign_vlan_to_group(group_id: str, vlan_pk: str, user=require_permission('prefix', 'update')):
    return _call_409(assign_vlan_to_group, vlan_pk, group_id, tenant_id=tenant_id_for_write(user=user), lookup_404=True)

@router.delete('/ipam/vlan-groups/{group_id}')
def api_delete_vlan_group(group_id: str, user=require_permission('prefix', 'delete')):
    return _delete_bool(delete_vlan_group, group_id, user, 'VLAN Group')

@router.get('/ipam/route-targets')
def api_list_route_targets(user=require_permission('prefix', 'view')):
    return {'items': list_route_targets(tenant_id=tenant_scope_for_user(user))}

@router.post('/ipam/route-targets', status_code=201)
def api_create_route_target(body: RouteTargetCreate, user=require_permission('prefix', 'create')):
    return _call_409(create_route_target, **body.model_dump(), tenant_id=tenant_id_for_write(user=user))

@router.delete('/ipam/route-targets/{rt_id}')
def api_delete_route_target(rt_id: str, user=require_permission('prefix', 'delete')):
    return _delete_bool(delete_route_target, rt_id, user, 'Route Target')

@router.get('/ipam/vrfs/{vrf_id}/route-targets')
def api_get_vrf_route_targets(vrf_id: str, user=require_permission('prefix', 'view')):
    return _call_409(get_vrf_route_targets, vrf_id, tenant_id=tenant_scope_for_user(user), lookup_404=True)

@router.put('/ipam/vrfs/{vrf_id}/route-targets')
def api_set_vrf_route_targets(vrf_id: str, body: VRFRouteTargetsUpdate, user=require_permission('prefix', 'update')):
    return _call_409(set_vrf_route_targets, vrf_id, **body.model_dump(), tenant_id=tenant_id_for_write(user=user), lookup_404=True)

@router.get('/ipam/rirs')
def api_list_rirs(user=require_permission('prefix', 'view')):
    return {'items': list_rirs(tenant_id=tenant_scope_for_user(user))}

@router.post('/ipam/rirs', status_code=201)
def api_create_rir(body: RIRCreate, user=require_permission('prefix', 'create')):
    return _call_409(create_rir, **body.model_dump(), tenant_id=tenant_id_for_write(user=user))

@router.delete('/ipam/rirs/{rir_id}')
def api_delete_rir(rir_id: str, user=require_permission('prefix', 'delete')):
    _call_409(delete_rir, rir_id, tenant_id=tenant_id_for_write(user=user), not_found='RIR not found')
    return {'ok': True}

@router.get('/ipam/aggregates')
def api_list_aggregates(rir_id: str = Query(default=''), user=require_permission('prefix', 'view')):
    return {'items': list_aggregates(tenant_id=tenant_scope_for_user(user), rir_id=rir_id)}

@router.post('/ipam/aggregates', status_code=201)
def api_create_aggregate(body: AggregateCreate, user=require_permission('prefix', 'create')):
    return _call_409(create_aggregate, **body.model_dump(), tenant_id=tenant_id_for_write(user=user))

@router.delete('/ipam/aggregates/{aggregate_id}')
def api_delete_aggregate(aggregate_id: str, user=require_permission('prefix', 'delete')):
    return _delete_bool(delete_aggregate, aggregate_id, user, 'Aggregate')

@router.get('/ipam/asns')
def api_list_asns(rir_id: str = Query(default=''), user=require_permission('prefix', 'view')):
    return {'items': list_asns(tenant_id=tenant_scope_for_user(user), rir_id=rir_id)}

@router.post('/ipam/asns', status_code=201)
def api_create_asn(body: ASNCreate, user=require_permission('prefix', 'create')):
    tenant_id = tenant_id_for_write(user=user)
    if body.site_id:
        enforce_resource_scope(user, 'prefix', 'create', tenant_id=tenant_id, site_id=body.site_id)
    return _call_409(create_asn, **body.model_dump(), tenant_id=tenant_id)

@router.delete('/ipam/asns/{asn_id}')
def api_delete_asn(asn_id: str, user=require_permission('prefix', 'delete')):
    return _delete_bool(delete_asn, asn_id, user, 'ASN')

class IPAMEventIngestRequest(BaseModel):
    event_type: str = ''
    raw_message: str = ''
    device_id: str = ''
    device_ip: str = ''
    hostname: str = ''

@router.post('/ipam/events/ingest')
def api_ingest_ipam_network_event(body: IPAMEventIngestRequest, user=require_role('Operator')):
    from services.ipam_event_refresh_service import ingest_network_change_event
    dev_id = str(body.device_id or '').strip()
    dev_ip = str(body.device_ip or '').strip()
    hostname = str(body.hostname or '').strip()
    if dev_id or dev_ip or hostname:
        user_tenant = tenant_scope_for_user(user)
        with _db() as conn:
            dev_row = None
            base_sql = """SELECT d.id, COALESCE(NULLIF(btrim(d.tenant_id), ''), ?) AS tenant_id,
                                 COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id
                            FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id"""
            if dev_id:
                dev_row = conn.execute(f'{base_sql} WHERE d.id = ? LIMIT 1', (DEFAULT_TENANT_ID, dev_id)).fetchone()
            elif dev_ip:
                dev_row = conn.execute(f'{base_sql} WHERE TRIM(d.ip_address) = ? LIMIT 1', (DEFAULT_TENANT_ID, dev_ip)).fetchone()
            elif hostname:
                dev_row = conn.execute(f'{base_sql} WHERE LOWER(TRIM(d.hostname)) = LOWER(?) LIMIT 1', (DEFAULT_TENANT_ID, hostname)).fetchone()
            if dev_row is not None:
                dev_tenant = str(dev_row['tenant_id'] or DEFAULT_TENANT_ID)
                dev_site = str(dev_row['site_id'] or '') or None
                if user_tenant is not None and dev_tenant != user_tenant:
                    raise HTTPException(status_code=403, detail='Device belongs to a different security tenant')
                enforce_resource_scope(user, 'prefix', 'update', tenant_id=dev_tenant, site_id=dev_site, conn=conn)
    return ingest_network_change_event(**body.model_dump())
