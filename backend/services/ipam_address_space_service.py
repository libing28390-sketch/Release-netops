"""Explicit routing-domain identity for IPAM resources."""
from __future__ import annotations
import ipaddress
import uuid
from datetime import datetime, timezone
from database import get_db_connection
from services.audit_service import log_audit_event
_SPACE_SELECT = (
    "SELECT s.id, s.security_tenant_id, s.name, s.kind, s.vrf_id, "
    "v.vrf_name, s.status, s.revision, s.created_at, s.updated_at "
    "FROM ipam_address_spaces s LEFT JOIN vrfs v ON v.id = s.vrf_id"
)
_PREFIX_COLS = (
    "p.id, p.prefix, p.revision, p.vrf_id, p.vlan_id, p.site_id, p.tenant_id, "
    "p.address_space_id, p.status, p.name, p.gateway, p.description, p.created_at, p.updated_at"
)

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def lock_ipam_scope( conn, *, security_tenant_id: str, address_space_id: str | None = None, vrf_id: str | None = None,) -> None:
    """Serialize writes that can claim the same address identity."""
    tenant = str(security_tenant_id or 'tenant-default').strip() or 'tenant-default'
    space = str(address_space_id or '').strip()
    key = f"nexora:ipam:space:{tenant}:{space}" if space else f"nexora:ipam:legacy:{tenant}:{str(vrf_id or '').strip()}"
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(?, 0))', (key,))

def _lock_scopes(conn, scopes: set[tuple[str, str, str]]) -> None:
    for tenant_key, scope_id, scope_vrf in sorted(scopes):
        lock_ipam_scope(conn, security_tenant_id=tenant_key, address_space_id=scope_id, vrf_id=scope_vrf)

def _get_address_space(conn, address_space_id: str, security_tenant_id: str | None = None) -> dict | None:
    sql, params = f"{_SPACE_SELECT} WHERE s.id = ?", [address_space_id]
    if security_tenant_id is not None:
        sql += " AND s.security_tenant_id = ?"
        params.append(security_tenant_id)
    row = conn.execute(sql, tuple(params)).fetchone()
    return dict(row) if row else None

def _load_prefix(conn, prefix_id: str, *, for_update: bool = False) -> dict | None:
    lock = ' FOR UPDATE' if for_update else ''
    row = conn.execute(f'SELECT {_PREFIX_COLS} FROM prefixes p WHERE p.id = ?{lock}', (prefix_id,)).fetchone()
    return dict(row) if row else None

def _dedupe_blockers(blockers: list[dict]) -> list[dict]:
    seen, out = set(), []
    for b in blockers:
        key = (str(b.get('code') or ''), str(b.get('message') or ''))
        if key not in seen:
            seen.add(key)
            out.append(b)
    return out

def _audit_prefix_space(
    conn, audit_context: dict | None, *, event_type: str, summary: str,
    prefix_id: str, target_name: str = '', before: dict, after: dict, details: dict,
) -> None:
    if not audit_context:
        return
    kwargs = dict(
        event_type=event_type, category='ipam', severity='warning', status='success',
        summary=summary, actor_id=audit_context.get('actor_id'),
        actor_username=audit_context.get('actor_username'), actor_role=audit_context.get('actor_role'),
        request_id=audit_context.get('request_id'), target_type='prefix', target_id=prefix_id,
        before=before, after=after, details=details, conn=conn,
    )
    if target_name:
        kwargs['target_name'] = target_name
    log_audit_event(**kwargs)

def list_address_spaces(*, security_tenant_id: str | None = None, include_inactive: bool = False) -> list[dict]:
    conn = get_db_connection()
    try:
        sql, params = f"{_SPACE_SELECT} WHERE 1 = 1", []
        if security_tenant_id is not None:
            sql += " AND s.security_tenant_id = ?"
            params.append(security_tenant_id)
        if not include_inactive:
            sql += " AND s.status = 'active'"
        sql += " ORDER BY s.kind, lower(s.name), s.id"
        return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]
    finally:
        conn.close()

def ensure_vrf_address_space(conn, *, vrf_id: str, security_tenant_id: str, name: str | None = None) -> dict:
    """Return/create the unique address space for a verified VRF identity."""
    vrf_key, tenant_key = str(vrf_id or '').strip(), str(security_tenant_id or '').strip()
    if not vrf_key or not tenant_key:
        raise ValueError('VRF and security tenant are required to resolve an address space')
    vrf = conn.execute("SELECT id, vrf_name, tenant_id FROM vrfs WHERE id = ?", (vrf_key,)).fetchone()
    if not vrf:
        raise ValueError('VRF not found')
    if str(vrf['tenant_id'] or '') != tenant_key:
        raise ValueError('VRF does not belong to this security tenant')
    existing = conn.execute("SELECT id, security_tenant_id FROM ipam_address_spaces WHERE vrf_id = ?", (vrf_key,)).fetchone()
    if existing:
        if str(existing['security_tenant_id']) != tenant_key:
            raise ValueError('VRF is already mapped to a different security tenant')
        result = _get_address_space(conn, str(existing['id']), tenant_key)
        if not result:
            raise ValueError('VRF address-space mapping is inconsistent')
        return result
    space_name = str(name or vrf['vrf_name'] or f"VRF {vrf_key}").strip() or f"VRF {vrf_key}"
    if conn.execute( "SELECT 1 FROM ipam_address_spaces WHERE security_tenant_id = ? AND lower(btrim(name)) = lower(btrim(?)) LIMIT 1",  (tenant_key, space_name),).fetchone():
        space_name = f"VRF {space_name} [{vrf_key}]"
    now = _utc_now()
    conn.execute(
        """INSERT INTO ipam_address_spaces
               (id, security_tenant_id, name, kind, vrf_id, status, revision, created_at, updated_at)
           VALUES (?, ?, ?, 'vrf', ?, 'active', 1, ?, ?) ON CONFLICT DO NOTHING""",
        (f"as-vrf:{vrf_key}", tenant_key, space_name, vrf_key, now, now),
    )
    row = conn.execute("SELECT id, security_tenant_id FROM ipam_address_spaces WHERE vrf_id = ?", (vrf_key,)).fetchone()
    if not row or str(row['security_tenant_id']) != tenant_key:
        raise ValueError('VRF address-space mapping could not be created')
    result = _get_address_space(conn, str(row['id']), tenant_key)
    if not result:
        raise ValueError('VRF address-space mapping could not be loaded')
    return result

def create_address_space(*, name: str, kind: str, vrf_id: str | None, security_tenant_id: str) -> dict:
    norm_name, norm_kind = str(name or '').strip(), str(kind or '').strip().lower()
    tenant_key, norm_vrf = str(security_tenant_id or '').strip(), str(vrf_id or '').strip()
    if not tenant_key:
        raise ValueError('Security tenant is required')
    if not norm_name:
        raise ValueError('Address-space name is required')
    if norm_kind not in {'global', 'vrf'}:
        raise ValueError('Address-space kind must be global or vrf')
    if norm_kind == 'global' and norm_vrf:
        raise ValueError('Global address spaces must not reference a VRF')
    if norm_kind == 'vrf' and not norm_vrf:
        raise ValueError('VRF address spaces require a VRF')
    conn = get_db_connection()
    try:
        if conn.execute( "SELECT id FROM ipam_address_spaces WHERE security_tenant_id = ? AND lower(btrim(name)) = lower(btrim(?)) LIMIT 1",  (tenant_key, norm_name),).fetchone():
            raise ValueError('Address-space name already exists in this security tenant')
        if norm_kind == 'vrf':
            if conn.execute('SELECT id FROM ipam_address_spaces WHERE vrf_id = ?', (norm_vrf,)).fetchone():
                raise ValueError('VRF already has an address-space mapping')
            space = ensure_vrf_address_space(conn, vrf_id=norm_vrf, security_tenant_id=tenant_key, name=norm_name)
            conn.commit()
            return space
        now, space_id = _utc_now(), f"as-global:{uuid.uuid4().hex}"
        conn.execute(
            """INSERT INTO ipam_address_spaces
                   (id, security_tenant_id, name, kind, vrf_id, status, revision, created_at, updated_at)
               VALUES (?, ?, ?, 'global', NULL, 'active', 1, ?, ?)""",
            (space_id, tenant_key, norm_name, now, now),
        )
        conn.commit()
        return _get_address_space(conn, space_id, tenant_key) or {}
    except Exception as exc:
        conn.rollback()
        if getattr(exc, 'sqlstate', '') == '23505':
            raise ValueError('Address-space identity or name already exists') from exc
        raise
    finally:
        conn.close()

def _load_tenant_addresses(conn, table: str, column: str, tenant_id: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    if table not in {'ipam_vips', 'ipam_dhcp_leases'} or column != 'address':
        return []
    rows = conn.execute(f"SELECT {column} FROM {table} WHERE COALESCE(tenant_id, 'tenant-default') = ?", (tenant_id,),).fetchall()
    parsed: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for row in rows:
        try:
            parsed.append(ipaddress.ip_address(str(row[column] or '').strip()))
        except ValueError:
            continue
    return parsed

def _addresses_in_network(
    conn, table: str, column: str, tenant_id: str, network,
    *, preloaded_addrs: list[ipaddress.IPv4Address | ipaddress.IPv6Address] | None = None,
) -> int:
    if table not in {'ipam_vips', 'ipam_dhcp_leases'} or column != 'address' or network is None:
        return 0
    addrs = _load_tenant_addresses(conn, table, column, tenant_id) if preloaded_addrs is None else preloaded_addrs
    return sum(1 for addr in addrs if addr.version == network.version and addr in network)

def _pool_range_details(pool: dict, owner_prefix: str) -> tuple[int, int, int] | None:
    try:
        net = ipaddress.ip_network(str(owner_prefix or ''), strict=False)
        s_txt, e_txt = str(pool.get('start_ip') or '').strip(), str(pool.get('end_ip') or '').strip()
        if '/' in s_txt or '/' in e_txt:
            return None
        start, end = ipaddress.ip_address(s_txt), ipaddress.ip_address(e_txt)
    except ValueError:
        return None
    if start.version != end.version or start.version != net.version or int(start) > int(end) or start not in net or end not in net:
        return None
    return start.version, int(start), int(end)

def _pool_mapping_impact(
    conn, prefix, address_space_id: str,
    *, prefetched_rows: list[dict] | None = None, prefetched_target_rows: list[dict] | None = None,
) -> tuple[dict, list[dict[str, str]]]:
    prefix_id, prefix_tenant = str(prefix['id']), str(prefix['tenant_id'] or '').strip()
    rows = [dict(r) for r in conn.execute(
        """SELECT pool.id, pool.prefix_id, pool.tenant_id, pool.address_space_id,
                  pool.start_ip, pool.end_ip, pool.management_mode, pool.allocation_allowed,
                  owner.address_space_id AS owner_address_space_id,
                  owner.tenant_id AS owner_tenant_id, owner.prefix AS owner_prefix
             FROM ipam_pools pool JOIN prefixes owner ON owner.id = pool.prefix_id
            WHERE pool.prefix_id = ? ORDER BY pool.id""",
        (prefix_id,),
    ).fetchall()] if prefetched_rows is None else prefetched_rows
    blockers: list[dict[str, str]] = []
    valid_current: list[tuple[dict, tuple[int, int, int]]] = []
    examples = [
        {
            'pool_id': str(r.get('id') or ''), 'start_ip': str(r.get('start_ip') or ''),
            'end_ip': str(r.get('end_ip') or ''), 'management_mode': r.get('management_mode'),
            'policy_pending': r.get('management_mode') is None or r.get('allocation_allowed') is None,
        }
        for r in rows[:5]
    ]
    for pool in rows:
        pid = str(pool.get('id') or '')
        if str(pool.get('tenant_id') or '').strip() != prefix_tenant or str(pool.get('owner_tenant_id') or '') != prefix_tenant:
            blockers.append({'code': 'pool_tenant_mismatch', 'message': f'Pool {pid} tenant does not match its Prefix security tenant'})
        elif str(pool.get('address_space_id') or '').strip() or str(pool.get('owner_address_space_id') or '').strip():
            blockers.append({'code': 'pool_scope_inconsistent', 'message': f'Pool {pid} already has an address-space mapping that must be reviewed'})
        elif not (rd := _pool_range_details(pool, str(pool.get('owner_prefix') or ''))):
            blockers.append({'code': 'pool_range_invalid', 'message': f'Pool {pid} has an invalid range or range outside its Prefix'})
        else:
            valid_current.append((pool, rd))
    for i, (pool, (fam, start, end)) in enumerate(valid_current):
        for other, (ofam, ostart, oend) in valid_current[i + 1:]:
            if fam == ofam and start <= oend and ostart <= end:
                blockers.append({'code': 'pool_range_overlap', 'message': f"Pools {pool.get('id')} and {other.get('id')} overlap"})
    target_rows = [dict(r) for r in conn.execute(
        """SELECT pool.id, pool.prefix_id, pool.tenant_id, pool.address_space_id,
                  pool.start_ip, pool.end_ip, owner.address_space_id AS owner_address_space_id,
                  owner.tenant_id AS owner_tenant_id, owner.prefix AS owner_prefix
             FROM ipam_pools pool JOIN prefixes owner ON owner.id = pool.prefix_id
            WHERE pool.prefix_id <> ? AND (pool.address_space_id = ? OR owner.address_space_id = ?)""",
        (prefix_id, address_space_id, address_space_id),
    ).fetchall()] if prefetched_target_rows is None else [r for r in prefetched_target_rows if str(r.get('prefix_id') or '') != prefix_id]
    conflict_samples: list[dict[str, str]] = []
    for cur_pool, (fam, start, end) in valid_current:
        for ex in target_rows:
            eid = str(ex.get('id') or '')
            if str(ex.get('tenant_id') or '').strip() != prefix_tenant or str(ex.get('owner_tenant_id') or '') != prefix_tenant:
                blockers.append({'code': 'target_pool_tenant_mismatch', 'message': f'Target-space Pool {eid} has a tenant mismatch'})
                continue
            ex_sp, ow_sp = str(ex.get('address_space_id') or '').strip(), str(ex.get('owner_address_space_id') or '').strip()
            if ex_sp and ow_sp and ex_sp != ow_sp:
                blockers.append({'code': 'target_pool_scope_inconsistent', 'message': f'Target-space Pool {eid} conflicts with its Prefix scope'})
                continue
            if (ex_sp or ow_sp) != address_space_id:
                continue
            ex_rd = _pool_range_details(ex, str(ex.get('owner_prefix') or ''))
            if not ex_rd:
                blockers.append({'code': 'target_pool_range_invalid', 'message': f'Target-space Pool {eid} has an invalid range'})
                continue
            if fam == ex_rd[0] and start <= ex_rd[2] and ex_rd[1] <= end:
                blockers.append({'code': 'pool_range_overlap', 'message': f"Pool {cur_pool.get('id')} overlaps target-space Pool {eid}"})
                if len(conflict_samples) < 5:
                    conflict_samples.append({
                        'pool_id': str(cur_pool.get('id') or ''), 'conflicting_pool_id': eid,
                        'start_ip': str(cur_pool.get('start_ip') or ''), 'end_ip': str(cur_pool.get('end_ip') or ''),
                    })
    impact = {
        'pools': len(rows),
        'pools_to_map': sum(1 for p, _ in valid_current if not p.get('address_space_id')),
        'pool_samples': examples,
        'pool_conflicts': conflict_samples,
    }
    return impact, _dedupe_blockers(blockers)

def _prefix_resolution_preview(
    conn, prefix, address_space_id: str,
    *,
    target_space: dict | None = None,
    has_prefetched_target: bool = False,
    prefetched_address_count: int | None = None,
    prefetched_pools: list[dict] | None = None,
    prefetched_target_pools: list[dict] | None = None,
    preloaded_vips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] | None = None,
    preloaded_leases: list[ipaddress.IPv4Address | ipaddress.IPv6Address] | None = None,
    prefetched_conflict_count: int | None = None,
    prefetched_duplicate_cidrs: dict[str, set[str]] | None = None,
) -> dict:
    prefix_tenant = str(prefix['tenant_id'] or '').strip()
    if not prefix_tenant:
        return {
            'can_confirm': False, 'target_space': None, 'impact': {},
            'blockers': [{'code': 'prefix_tenant_unknown', 'message': 'Prefix tenant is unknown; confirm its security tenant before mapping'}],
        }
    target = target_space if has_prefetched_target else _get_address_space(conn, address_space_id, prefix_tenant)
    if not target:
        return {
            'can_confirm': False, 'target_space': None, 'impact': {},
            'blockers': [{'code': 'target_space_unavailable', 'message': 'Target address space is missing or belongs to another tenant'}],
        }
    blockers: list[dict[str, str]] = []
    if target['status'] != 'active':
        blockers.append({'code': 'target_space_inactive', 'message': 'Target address space is inactive'})
    if str(prefix['address_space_id'] or '').strip():
        blockers.append({'code': 'prefix_already_mapped', 'message': 'Prefix is already mapped; moving a mapped prefix requires a separate operation'})
    cur_vrf, tgt_vrf = str(prefix['vrf_id'] or '').strip(), str(target['vrf_id'] or '').strip()
    if cur_vrf and cur_vrf != tgt_vrf:
        blockers.append({'code': 'vrf_mismatch', 'message': 'Target address space does not match the Prefix VRF'})
    try:
        network = ipaddress.ip_network(str(prefix['prefix']), strict=False)
    except ValueError:
        network = None
        blockers.append({'code': 'invalid_prefix', 'message': 'Prefix CIDR is invalid'})
    prefix_id = str(prefix['id'])
    if network is not None:
        if prefetched_duplicate_cidrs is not None:
            has_dup_cidr = bool(prefetched_duplicate_cidrs.get(str(network), set()) - {prefix_id})
        else:
            has_dup_cidr = conn.execute(
                "SELECT id FROM prefixes WHERE address_space_id = ? AND prefix_cidr = ? AND id <> ? LIMIT 1",
                (address_space_id, str(network), prefix_id),
            ).fetchone() is not None
        if has_dup_cidr:
            blockers.append({'code': 'duplicate_prefix_cidr', 'message': 'Target address space already has this CIDR'})
    address_count = (
        int((conn.execute('SELECT COUNT(*) AS cnt FROM ip_addresses WHERE subnet_id = ?', (prefix_id,)).fetchone() or {'cnt': 0})['cnt'])
        if prefetched_address_count is None else prefetched_address_count
    )
    pool_impact, pool_blockers = _pool_mapping_impact(
        conn, prefix, address_space_id,
        prefetched_rows=prefetched_pools, prefetched_target_rows=prefetched_target_pools,
    )
    blockers.extend(pool_blockers)
    tenant_for_net = str(prefix['tenant_id'] or 'tenant-default')
    vip_count = _addresses_in_network(conn, 'ipam_vips', 'address', tenant_for_net, network, preloaded_addrs=preloaded_vips)
    lease_count = _addresses_in_network(conn, 'ipam_dhcp_leases', 'address', tenant_for_net, network, preloaded_addrs=preloaded_leases)
    address_conflict_count = 0
    if network is not None and address_count:
        if prefetched_conflict_count is None:
            cnt_row = conn.execute(
                """SELECT COUNT(*) AS cnt
                     FROM ip_addresses src
                    WHERE src.subnet_id = ? AND src.address_inet IS NOT NULL
                      AND COALESCE(src.status, 'active') NOT IN ('released', 'available')
                      AND EXISTS (
                          SELECT 1 FROM ip_addresses dst
                           WHERE dst.address_space_id = ? AND dst.address_inet = src.address_inet
                             AND dst.subnet_id <> ? AND COALESCE(dst.status, 'active') NOT IN ('released', 'available')
                      )""",
                (prefix_id, address_space_id, prefix_id),
            ).fetchone()
            address_conflict_count = int(cnt_row['cnt'] if cnt_row else 0)
        else:
            address_conflict_count = prefetched_conflict_count
        if address_conflict_count:
            blockers.append({  'code': 'duplicate_active_ip',  'message': 'Target address space already contains one or more active IP addresses in this Prefix', })
    return {
        'can_confirm': not blockers, 'target_space': target, 'blockers': blockers,
        'impact': {
            'ip_addresses': address_count, 'pools': int(pool_impact['pools']),
            'pools_to_map': pool_impact['pools_to_map'], 'pool_samples': pool_impact['pool_samples'],
            'pool_conflicts': pool_impact['pool_conflicts'], 'vips': vip_count,
            'leases': lease_count, 'conflicting_active_addresses': address_conflict_count,
        },
    }

def _preview_prefix_envelope(prefix_id: str, address_space_id: str, security_tenant_id: str | None, fn) -> dict | None:
    conn = get_db_connection()
    try:
        prefix = _load_prefix(conn, prefix_id)
        if not prefix:
            return None
        if security_tenant_id is not None and str(prefix.get('tenant_id') or '').strip() != str(security_tenant_id):
            return None
        return {
            'prefix_id': prefix_id, 'prefix': str(prefix.get('prefix') or ''),
            'current_address_space_id': prefix.get('address_space_id'),
            'current_vrf_id': prefix.get('vrf_id'),
            'expected_updated_at': str(prefix.get('updated_at') or ''),
            'expected_revision': int(prefix.get('revision') or 1),
            **fn(conn, prefix, address_space_id),
        }
    finally:
        conn.close()

def preview_prefix_address_space(prefix_id: str, *, address_space_id: str, security_tenant_id: str | None = None) -> dict | None:
    return _preview_prefix_envelope(prefix_id, address_space_id, security_tenant_id, _prefix_resolution_preview)

def resolve_prefix_address_space(
    prefix_id: str, *, address_space_id: str, expected_updated_at: str, confirmed: bool,
    security_tenant_id: str | None = None, expected_revision: int | None = None, audit_context: dict | None = None,
) -> dict:
    if not confirmed:
        raise ValueError('Explicit address-space confirmation is required')
    if not str(expected_updated_at or '').strip():
        raise ValueError('Prefix revision is required')
    conn = get_db_connection()
    try:
        initial = _load_prefix(conn, prefix_id)
        if not initial:
            raise ValueError('Prefix not found')
        prefix_tenant = str(initial['tenant_id'] or '').strip()
        if not prefix_tenant or (security_tenant_id is not None and prefix_tenant != str(security_tenant_id)):
            raise ValueError('Prefix is not available in this security tenant')
        target = conn.execute( 'SELECT id, security_tenant_id, kind, vrf_id, status FROM ipam_address_spaces WHERE id = ?',  (address_space_id,),).fetchone()
        if not target or str(target['security_tenant_id'] or '') != prefix_tenant:
            raise ValueError('Address space not found in this security tenant')
        _lock_scopes(conn, {
            (prefix_tenant, str(initial.get('address_space_id') or '').strip(), str(initial.get('vrf_id') or '').strip()),
            (prefix_tenant, str(target['id'] or '').strip(), str(target['vrf_id'] or '').strip()),
        })
        prefix = _load_prefix(conn, prefix_id, for_update=True)
        if not prefix:
            raise ValueError('Prefix not found')
        prefix_tenant = str(prefix['tenant_id'] or '').strip()
        if not prefix_tenant or (security_tenant_id is not None and prefix_tenant != str(security_tenant_id)):
            raise ValueError('Prefix is not available in this security tenant')
        if (
            str(prefix['updated_at'] or '') != str(expected_updated_at)
            or (expected_revision is not None and int(prefix.get('revision') or 1) != int(expected_revision))
            or str(prefix.get('address_space_id') or '') != str(initial.get('address_space_id') or '')
            or str(prefix.get('vrf_id') or '') != str(initial.get('vrf_id') or '')
        ):
            raise ValueError('Prefix changed after preview; refresh and review the mapping again')
        locked_target = conn.execute( 'SELECT id, security_tenant_id, kind, vrf_id, status FROM ipam_address_spaces WHERE id = ? FOR UPDATE',  (address_space_id,),).fetchone()
        if (
            not locked_target or str(locked_target['security_tenant_id'] or '') != prefix_tenant
            or str(locked_target['status'] or '') != 'active'
            or str(locked_target['vrf_id'] or '') != str(target['vrf_id'] or '')
        ):
            raise ValueError('Address-space mapping changed after preview; refresh and retry')
        preview = _prefix_resolution_preview(conn, prefix, address_space_id)
        if not preview['can_confirm']:
            raise ValueError('; '.join(i['message'] for i in preview['blockers']))
        target = preview['target_space']
        target_vrf, now = str(target['vrf_id'] or ''), _utc_now()
        conn.execute(
            "UPDATE prefixes SET address_space_id = ?, vrf_id = ?, updated_at = ?, revision = revision + 1 WHERE id = ? AND address_space_id IS NULL",
            (address_space_id, target_vrf or None, now, prefix_id),
        )
        conn.execute(
            "UPDATE ip_addresses SET address_space_id = ?, vrf_id = ?, tenant_id = ?, site_id = ?, updated_at = ?, revision = revision + 1 WHERE subnet_id = ?",
            (address_space_id, target_vrf, prefix_tenant, str(prefix['site_id'] or ''), now, prefix_id),
        )
        pool_upd = conn.execute(
            "UPDATE ipam_pools SET address_space_id = ?, updated_at = ?, revision = revision + 1 WHERE prefix_id = ? AND address_space_id IS NULL AND tenant_id = ?",
            (address_space_id, now, prefix_id, prefix_tenant),
        )
        mapped_pools = int(getattr(pool_upd, 'rowcount', 0) or 0)
        if mapped_pools != int(preview['impact'].get('pools_to_map') or 0):
            raise ValueError('Pool rows changed after preview; refresh and review the mapping again')
        impact = {**preview['impact'], 'pools_mapped': mapped_pools}
        result = {
            'ok': True, 'prefix_id': prefix_id, 'address_space_id': address_space_id,
            'address_space_name': target['name'], 'vrf_id': target_vrf or None, 'updated_at': now,
            'expected_revision': int(prefix.get('revision') or 1) + 1, 'impact': impact,
        }
        _audit_prefix_space(
            conn, audit_context, event_type='ipam.prefix.resolve_address_space',
            summary=f'Resolved address space for Prefix {prefix_id}', prefix_id=prefix_id,
            before=prefix, after=result, details={'address_space_id': address_space_id, 'impact': impact},
        )
        conn.commit()
        return result
    except Exception as exc:
        conn.rollback()
        if getattr(exc, 'sqlstate', '') == '23505':
            raise ValueError('Address-space resolution conflicts with an existing Prefix/IP identity')
        raise
    finally:
        conn.close()

def _prefix_address_space_move_preview(conn, prefix: dict, address_space_id: str) -> dict:
    tenant_id = str(prefix.get('tenant_id') or '').strip()
    source_space_id = str(prefix.get('address_space_id') or '').strip()
    if not tenant_id:
        return {'can_confirm': False, 'target_space': None, 'source_space': None, 'impact': {},
                'blockers': [{'code': 'prefix_tenant_unknown', 'message': 'Prefix tenant is unknown'}]}
    source_space = _get_address_space(conn, source_space_id, tenant_id) if source_space_id else None
    target_space = _get_address_space(conn, address_space_id, tenant_id)
    blockers: list[dict[str, str]] = []
    if not source_space:
        blockers.append({'code': 'source_space_unavailable', 'message': 'Current address space is missing or belongs to another tenant'})
    if not target_space:
        return {'can_confirm': False, 'target_space': None, 'source_space': source_space, 'impact': {},
                'blockers': blockers + [{'code': 'target_space_unavailable', 'message': 'Target address space is missing or belongs to another tenant'}]}
    if not source_space_id:
        blockers.append({'code': 'prefix_not_mapped', 'message': 'Only a mapped Prefix can be moved'})
    elif source_space_id == str(address_space_id or '').strip():
        blockers.append({'code': 'same_address_space', 'message': 'Prefix is already in the target address space'})
    if source_space and str(prefix.get('vrf_id') or '').strip() != str(source_space.get('vrf_id') or '').strip():
        blockers.append({'code': 'source_scope_inconsistent', 'message': 'Prefix VRF does not match its current address space'})
    if target_space.get('status') != 'active':
        blockers.append({'code': 'target_space_inactive', 'message': 'Target address space is inactive'})
    try:
        network = ipaddress.ip_network(str(prefix.get('prefix') or ''), strict=False)
    except ValueError:
        network = None
        blockers.append({'code': 'invalid_prefix', 'message': 'Prefix CIDR is invalid'})
    prefix_id = str(prefix['id'])
    if network is not None:
        if prefetched_duplicate_cidrs is not None:
            has_dup_cidr = bool(prefetched_duplicate_cidrs.get(str(network), set()) - {prefix_id})
        else:
            has_dup_cidr = conn.execute(
                "SELECT id FROM prefixes WHERE address_space_id = ? AND prefix_cidr = ? AND id <> ? LIMIT 1",
                (address_space_id, str(network), prefix_id),
            ).fetchone() is not None
        if has_dup_cidr:
            blockers.append({'code': 'duplicate_prefix_cidr', 'message': 'Target address space already has this CIDR'})
    address_rows = conn.execute( "SELECT id, address_inet, address_space_id, tenant_id, status FROM ip_addresses WHERE subnet_id = ? ORDER BY id",  (prefix_id,),).fetchall()
    consistent_ids: list[str] = []
    for row in address_rows:
        if str(row['address_space_id'] or '').strip() != source_space_id or str(row['tenant_id'] or '').strip() != tenant_id:
            blockers.append({'code': 'ip_scope_inconsistent', 'message': f"Registered IP {row['id']} does not match the Prefix's current scope"})
        elif row['address_inet'] is not None:
            consistent_ids.append(str(row['id']))
    address_conflicts = 0
    if consistent_ids:
        cnt_row = conn.execute(
            """SELECT COUNT(*) AS cnt FROM ip_addresses src
                WHERE src.id = ANY(?)
                  AND EXISTS (
                      SELECT 1 FROM ip_addresses dst
                       WHERE dst.address_space_id = ? AND dst.address_inet = src.address_inet AND dst.id <> src.id
                  )""",
            (consistent_ids, address_space_id),
        ).fetchone()
        address_conflicts = int(cnt_row['cnt'] if cnt_row else 0)
    if address_conflicts:
        blockers.append({'code': 'duplicate_target_ip', 'message': 'Target address space already contains one or more registered IPs from this Prefix'})
    pool_count = int(conn.execute('SELECT COUNT(*) FROM ipam_pools WHERE prefix_id = ?', (prefix_id,)).fetchone()[0])
    vip_count = _addresses_in_network(conn, 'ipam_vips', 'address', tenant_id, network)
    lease_count = _addresses_in_network(conn, 'ipam_dhcp_leases', 'address', tenant_id, network)
    if pool_count:
        blockers.append({'code': 'prefix_has_pools', 'message': 'Move the Prefix address pools in a separate reviewed operation first'})
    if vip_count:
        blockers.append({'code': 'prefix_has_vips', 'message': 'Review VIP address-space ownership before moving this Prefix'})
    if lease_count:
        blockers.append({'code': 'prefix_has_leases', 'message': 'Review DHCP lease address-space ownership before moving this Prefix'})
    return {
        'can_confirm': not blockers, 'source_space': source_space, 'target_space': target_space, 'blockers': blockers,
        'impact': { 'ip_addresses': len(address_rows), 'pools': pool_count,  'vips': vip_count, 'leases': lease_count, 'conflicting_addresses': address_conflicts,},
    }

def preview_prefix_address_space_move(prefix_id: str, *, address_space_id: str, security_tenant_id: str | None = None) -> dict | None:
    return _preview_prefix_envelope(prefix_id, address_space_id, security_tenant_id, _prefix_address_space_move_preview)

def move_prefix_address_space(
    prefix_id: str, *, address_space_id: str, expected_updated_at: str, expected_revision: int,
    confirmed: bool, security_tenant_id: str | None = None, audit_context: dict | None = None,
) -> dict:
    if not confirmed:
        raise ValueError('Explicit address-space move confirmation is required')
    if not str(expected_updated_at or '').strip() or expected_revision < 1:
        raise ValueError('Prefix revision is required')
    conn = get_db_connection()
    try:
        initial = _load_prefix(conn, prefix_id)
        if not initial:
            raise ValueError('Prefix not found')
        tenant_id = str(initial.get('tenant_id') or '').strip()
        if not tenant_id or (security_tenant_id is not None and tenant_id != str(security_tenant_id)):
            raise ValueError('Prefix is not available in this security tenant')
        source_space_id = str(initial.get('address_space_id') or '').strip()
        if not source_space_id:
            raise ValueError('Only a mapped Prefix can be moved')
        source_space = _get_address_space(conn, source_space_id, tenant_id)
        target_space = _get_address_space(conn, address_space_id, tenant_id)
        if not source_space or not target_space:
            raise ValueError('Source or target address space is unavailable in this security tenant')
        _lock_scopes(conn, {
            (tenant_id, source_space_id, str(source_space.get('vrf_id') or '').strip()),
            (tenant_id, str(address_space_id).strip(), str(target_space.get('vrf_id') or '').strip()),
        })
        prefix = _load_prefix(conn, prefix_id, for_update=True)
        if not prefix:
            raise ValueError('Prefix not found')
        if (
            str(prefix.get('updated_at') or '') != str(expected_updated_at)
            or int(prefix.get('revision') or 1) != int(expected_revision)
            or str(prefix.get('address_space_id') or '').strip() != source_space_id
            or str(prefix.get('vrf_id') or '').strip() != str(initial.get('vrf_id') or '').strip()
        ):
            raise ValueError('Prefix changed after preview; refresh and review the move again')
        locked_target = conn.execute( 'SELECT id, security_tenant_id, kind, vrf_id, status FROM ipam_address_spaces WHERE id = ? FOR UPDATE',  (address_space_id,),).fetchone()
        if (
            not locked_target or str(locked_target['security_tenant_id'] or '') != tenant_id
            or str(locked_target['status'] or '') != 'active'
            or str(locked_target['vrf_id'] or '') != str(target_space.get('vrf_id') or '')
        ):
            raise ValueError('Target address space changed after preview; refresh and retry')
        address_rows = conn.execute('SELECT id, revision FROM ip_addresses WHERE subnet_id = ? ORDER BY id FOR UPDATE', (prefix_id,)).fetchall()
        preview = _prefix_address_space_move_preview(conn, prefix, address_space_id)
        if not preview['can_confirm']:
            raise ValueError('; '.join(i['message'] for i in preview['blockers']))
        target_vrf, now = str(target_space.get('vrf_id') or ''), _utc_now()
        conn.execute(
            "UPDATE prefixes SET address_space_id = ?, vrf_id = ?, updated_at = ?, revision = revision + 1 WHERE id = ? AND address_space_id = ? AND revision = ?",
            (address_space_id, target_vrf or None, now, prefix_id, source_space_id, expected_revision),
        )
        moved = conn.execute(
            "UPDATE ip_addresses SET address_space_id = ?, vrf_id = ?, site_id = ?, updated_at = ?, revision = revision + 1 WHERE subnet_id = ? AND address_space_id = ? AND tenant_id = ?",
            (address_space_id, target_vrf, str(prefix.get('site_id') or ''), now, prefix_id, source_space_id, tenant_id),
        )
        moved_count = int(getattr(moved, 'rowcount', 0) or 0)
        if moved_count != len(address_rows):
            raise ValueError('Registered IP rows changed after preview; refresh and review the move again')
        result = {
            'ok': True, 'prefix_id': prefix_id, 'source_address_space_id': source_space_id,
            'address_space_id': address_space_id, 'address_space_name': target_space['name'],
            'vrf_id': target_vrf or None, 'updated_at': now, 'expected_revision': expected_revision + 1,
            'impact': {**preview['impact'], 'ip_addresses_moved': moved_count},
        }
        _audit_prefix_space(
            conn, audit_context, event_type='ipam.prefix.move_address_space',
            summary=f'Moved Prefix {prefix_id} to another address space', prefix_id=prefix_id,
            before=prefix, after=result,
            details={'source_address_space_id': source_space_id, 'address_space_id': address_space_id,
                     'moved_ip_ids': [str(r['id']) for r in address_rows], 'impact': result['impact']},
        )
        conn.commit()
        return result
    except Exception as exc:
        conn.rollback()
        if getattr(exc, 'sqlstate', '') == '23505':
            raise ValueError('Address-space move conflicts with an existing Prefix/IP identity') from exc
        raise
    finally:
        conn.close()

def _normalized_batch_prefix_ids(prefix_ids: list[str]) -> list[str]:
    normalized = [str(v or '').strip() for v in prefix_ids]
    if not normalized or any(not v for v in normalized):
        raise ValueError('At least one non-empty Prefix ID is required')
    if len(normalized) > 100:
        raise ValueError('At most 100 Prefixes can be mapped in one batch')
    if len(set(normalized)) != len(normalized):
        raise ValueError('Prefix IDs must not contain duplicates')
    return normalized

def _load_prefix_rows_for_batch(conn, prefix_ids: list[str], *, for_update: bool = False) -> dict[str, dict]:
    lock_clause = ' FOR UPDATE OF p' if for_update else ''
    rows = conn.execute(
        f"SELECT {_PREFIX_COLS}, s.site_name FROM prefixes p LEFT JOIN sites s ON s.id = p.site_id WHERE p.id = ANY(?) ORDER BY p.id{lock_clause}",
        (prefix_ids,),
    ).fetchall()
    return {str(r['id']): dict(r) for r in rows}

def _prefix_address_space_batch_preview( conn, prefix_ids: list[str], address_space_id: str, *, security_tenant_id: str | None = None,) -> dict:
    norm_ids = _normalized_batch_prefix_ids(prefix_ids)
    norm_space = str(address_space_id or '').strip()
    if not norm_space:
        raise ValueError('Address-space ID is required')
    prefixes_by_id = _load_prefix_rows_for_batch(conn, norm_ids)
    missing = [pid for pid in norm_ids if pid not in prefixes_by_id]
    if missing:
        raise ValueError(f'Selected Prefix not found: {missing[0]}')
    for pid in norm_ids:
        prefix = prefixes_by_id[pid]
        if security_tenant_id is not None and str(prefix.get('tenant_id') or '').strip() != str(security_tenant_id):
            raise ValueError(f'Prefix {pid} is not available in this security tenant')
    known_tenants = {str(prefixes_by_id[pid].get('tenant_id') or '').strip() for pid in norm_ids} - {''}
    target_by_tenant = {t: _get_address_space(conn, norm_space, t) for t in known_tenants}
    all_batch_pools = [dict(raw) for raw in conn.execute(
        """SELECT pool.id, pool.prefix_id, pool.tenant_id, pool.address_space_id,
                  pool.start_ip, pool.end_ip, pool.management_mode, pool.allocation_allowed,
                  owner.address_space_id AS owner_address_space_id,
                  owner.prefix AS owner_prefix, owner.tenant_id AS owner_tenant_id
             FROM ipam_pools pool JOIN prefixes owner ON owner.id = pool.prefix_id
            WHERE pool.prefix_id = ANY(?) ORDER BY pool.id""",
        (norm_ids,),
    ).fetchall()]
    pools_by_prefix: dict[str, list[dict]] = {pid: [] for pid in norm_ids}
    for pool in all_batch_pools:
        pool_pid = str(pool.get('prefix_id') or '')
        if pool_pid in pools_by_prefix:
            pools_by_prefix[pool_pid].append(pool)
    target_pools: list[dict] = []
    ip_counts_by_prefix: dict[str, int] = {}
    conflict_counts_by_prefix: dict[str, int] = {}
    existing_cidrs_by_net: dict[str, set[str]] | None = None
    vips_by_tenant: dict[str, list[ipaddress.IPv4Address | ipaddress.IPv6Address]] = {}
    leases_by_tenant: dict[str, list[ipaddress.IPv4Address | ipaddress.IPv6Address]] = {}
    if any(target_by_tenant.values()):
        batch_cidrs: set[str] = set()
        for pid in norm_ids:
            try:
                batch_cidrs.add(str(ipaddress.ip_network(str(prefixes_by_id[pid].get('prefix') or ''), strict=False)))
            except ValueError:
                continue
        existing_cidrs_by_net = {}
        if batch_cidrs:
            for r in conn.execute(
                "SELECT id, prefix_cidr::text AS cidr FROM prefixes WHERE address_space_id = ? AND prefix_cidr = ANY(?::cidr[])",
                (norm_space, sorted(batch_cidrs)),
            ).fetchall():
                existing_cidrs_by_net.setdefault(str(r['cidr'] or ''), set()).add(str(r['id']))
        target_pools = [dict(r) for r in conn.execute(
            """SELECT pool.id, pool.prefix_id, pool.tenant_id, pool.address_space_id,
                      pool.start_ip, pool.end_ip, owner.address_space_id AS owner_address_space_id,
                      owner.tenant_id AS owner_tenant_id, owner.prefix AS owner_prefix
                 FROM ipam_pools pool JOIN prefixes owner ON owner.id = pool.prefix_id
                WHERE pool.address_space_id = ? OR owner.address_space_id = ?""",
            (norm_space, norm_space),
        ).fetchall()]
        ip_counts_by_prefix = {
            str(r['subnet_id']): int(r['cnt'] or 0)
            for r in conn.execute(
                'SELECT subnet_id, COUNT(*) AS cnt FROM ip_addresses WHERE subnet_id = ANY(?) GROUP BY subnet_id',
                (norm_ids,),
            ).fetchall()
        }
        if any(ip_counts_by_prefix.values()):
            conflict_counts_by_prefix = {
                str(r['subnet_id']): int(r['cnt'] or 0)
                for r in conn.execute(
                    """SELECT src.subnet_id, COUNT(*) AS cnt
                         FROM ip_addresses src
                        WHERE src.subnet_id = ANY(?) AND src.address_inet IS NOT NULL
                          AND COALESCE(src.status, 'active') NOT IN ('released', 'available')
                          AND EXISTS (
                              SELECT 1 FROM ip_addresses dst
                               WHERE dst.address_space_id = ? AND dst.address_inet = src.address_inet
                                 AND dst.subnet_id <> src.subnet_id
                                 AND COALESCE(dst.status, 'active') NOT IN ('released', 'available')
                          )
                        GROUP BY src.subnet_id""",
                    (norm_ids, norm_space),
                ).fetchall()
            }
        for t in known_tenants:
            if target_by_tenant.get(t):
                vips_by_tenant[t] = _load_tenant_addresses(conn, 'ipam_vips', 'address', t)
                leases_by_tenant[t] = _load_tenant_addresses(conn, 'ipam_dhcp_leases', 'address', t)
    items_by_id: dict[str, dict] = {}
    prefixes_by_net: dict[str, list[str]] = {}
    for pid in norm_ids:
        prefix = prefixes_by_id[pid]
        prefix_tenant = str(prefix.get('tenant_id') or '').strip()
        preview = _prefix_resolution_preview(
            conn, prefix, norm_space,
            target_space=target_by_tenant.get(prefix_tenant),
            has_prefetched_target=True,
            prefetched_address_count=ip_counts_by_prefix.get(pid, 0),
            prefetched_pools=pools_by_prefix[pid],
            prefetched_target_pools=target_pools,
            preloaded_vips=vips_by_tenant.get(prefix_tenant),
            preloaded_leases=leases_by_tenant.get(prefix_tenant),
            prefetched_conflict_count=conflict_counts_by_prefix.get(pid, 0),
            prefetched_duplicate_cidrs=existing_cidrs_by_net,
        )
        items_by_id[pid] = {
            'prefix_id': pid, 'prefix': str(prefix.get('prefix') or ''), 'site_name': str(prefix.get('site_name') or ''),
            'current_address_space_id': prefix.get('address_space_id'), 'current_vrf_id': prefix.get('vrf_id'),
            'expected_updated_at': str(prefix.get('updated_at') or ''), 'expected_revision': int(prefix.get('revision') or 1),
            'target_space': preview['target_space'], 'impact': dict(preview.get('impact') or {}),
            'blockers': list(preview.get('blockers') or []), 'can_confirm': bool(preview.get('can_confirm')),
        }
        try:
            prefixes_by_net.setdefault(str(ipaddress.ip_network(str(prefix.get('prefix') or ''), strict=False)), []).append(pid)
        except ValueError:
            pass
    for net_text, matching in prefixes_by_net.items():
        if len(matching) >= 2:
            dup_sites = sorted({str(prefixes_by_id[m].get('site_name') or '').strip() for m in matching if str(prefixes_by_id[m].get('site_name') or '').strip()})
            msg = f'Batch contains {len(matching)} Prefix records for CIDR {net_text}; verify whether these are duplicate records or valid reuse across routing domains'
            for pid in matching:
                items_by_id[pid]['blockers'].append({'code': 'duplicate_prefix_cidr_in_batch', 'message': msg, 'network': net_text, 'duplicate_count': len(matching), 'sites': dup_sites})
    prefixes_by_addr: dict[str, set[str]] = {}
    for row in conn.execute(
        """SELECT subnet_id, COALESCE(address_inet::text, address) AS address FROM ip_addresses
            WHERE subnet_id = ANY(?) AND COALESCE(status, 'active') NOT IN ('released', 'available')
              AND COALESCE(address_inet::text, address, '') <> '' ORDER BY address, subnet_id, id""",
        (norm_ids,),
    ).fetchall():
        try:
            canon = str(ipaddress.ip_address(str(row['address'] or '').strip()))
        except ValueError:
            continue
        prefixes_by_addr.setdefault(canon, set()).add(str(row['subnet_id']))
    for addr, matching in prefixes_by_addr.items():
        if len(matching) >= 2:
            for pid in matching:
                if pid in items_by_id:
                    items_by_id[pid]['blockers'].append({'code': 'duplicate_active_ip_in_batch', 'message': f'Active IP {addr} appears in more than one selected Prefix'})
    valid_ranges: list[tuple[str, str, tuple[int, int, int]]] = []
    for pool in all_batch_pools:
        pid = str(pool.get('prefix_id') or '')
        if pid not in items_by_id:
            continue
        expected_tenant = str(prefixes_by_id[pid].get('tenant_id') or '').strip()
        if str(pool.get('tenant_id') or '').strip() != expected_tenant or str(pool.get('owner_tenant_id') or '').strip() != expected_tenant or str(pool.get('address_space_id') or '').strip():
            continue
        if details := _pool_range_details(pool, str(pool.get('owner_prefix') or '')):
            valid_ranges.append((str(pool.get('id') or ''), pid, details))
    for i, (pool_id, pid, (fam, s, e)) in enumerate(valid_ranges):
        for oid, opid, (ofam, os, oe) in valid_ranges[i + 1:]:
            if pid != opid and fam == ofam and s <= oe and os <= e:
                msg = f'Pools {pool_id} and {oid} overlap within the selected address-space batch'
                for affected in (pid, opid):
                    items_by_id[affected]['blockers'].append({'code': 'pool_range_overlap_in_batch', 'message': msg})
    items = [items_by_id[pid] for pid in norm_ids]
    for item in items:
        item['blockers'] = _dedupe_blockers(item['blockers'])
        item['can_confirm'] = not item['blockers']
    totals = {k: sum(int((i.get('impact') or {}).get(k) or 0) for i in items)  for k in ('ip_addresses', 'pools', 'pools_to_map', 'vips', 'leases', 'conflicting_active_addresses')}
    blockers = [{'prefix_id': i['prefix_id'], 'prefix': i['prefix'], **b} for i in items for b in i['blockers']]
    target_spaces = [i.get('target_space') for i in items if i.get('target_space')]
    target_space = target_spaces[0] if target_spaces and all(str(s.get('id') or '') == str(target_spaces[0].get('id') or '') for s in target_spaces) else None
    return {
        'address_space_id': norm_space, 'target_space': target_space,
        'expected_target_revision': int(target_space.get('revision') or 1) if target_space else None,
        'selected_count': len(items), 'can_confirm': bool(target_space) and all(i['can_confirm'] for i in items),
        'items': items, 'totals': totals, 'blockers': blockers,
    }

def preview_prefix_address_space_batch(prefix_ids: list[str], *, address_space_id: str, security_tenant_id: str | None = None) -> dict:
    conn = get_db_connection()
    try:
        return _prefix_address_space_batch_preview(conn, prefix_ids, address_space_id, security_tenant_id=security_tenant_id)
    finally:
        conn.close()

def resolve_prefix_address_space_batch(
    items: list[dict], *, address_space_id: str, expected_target_revision: int, confirmed: bool,
    security_tenant_id: str | None = None, audit_context: dict | None = None,
) -> dict:
    if not confirmed:
        raise ValueError('Explicit address-space confirmation is required')
    norm_space = str(address_space_id or '').strip()
    if not norm_space:
        raise ValueError('Address-space ID is required')
    if not items or len(items) > 100:
        raise ValueError('Batch must contain between 1 and 100 Prefixes')
    item_by_id: dict[str, dict] = {}
    for item in items:
        pid, exp_ts, exp_rev = str(item.get('prefix_id') or '').strip(), str(item.get('expected_updated_at') or '').strip(), item.get('expected_revision')
        if not pid or not exp_ts or isinstance(exp_rev, bool) or not isinstance(exp_rev, int) or exp_rev < 1:
            raise ValueError('Each Prefix requires a valid ID, revision, and preview timestamp')
        if pid in item_by_id:
            raise ValueError('Prefix items must not contain duplicates')
        item_by_id[pid] = {'expected_updated_at': exp_ts, 'expected_revision': exp_rev}
    prefix_ids = list(item_by_id)
    conn = get_db_connection()
    try:
        initial = _load_prefix_rows_for_batch(conn, prefix_ids)
        missing = [pid for pid in prefix_ids if pid not in initial]
        if missing:
            raise ValueError(f'Selected Prefix not found: {missing[0]}')
        tenants = {str(r.get('tenant_id') or '').strip() for r in initial.values()}
        if '' in tenants or len(tenants) != 1:
            raise ValueError('A batch must contain Prefixes from one known security tenant')
        tenant_key = next(iter(tenants))
        if security_tenant_id is not None and tenant_key != str(security_tenant_id):
            raise ValueError('Selected Prefixes are not available in this security tenant')
        initial_target = _get_address_space(conn, norm_space, tenant_key)
        if not initial_target:
            raise ValueError('Address space not found in this security tenant')
        scopes = {(tenant_key, str(r.get('address_space_id') or '').strip(), str(r.get('vrf_id') or '').strip()) for r in initial.values()}
        scopes.add((tenant_key, norm_space, str(initial_target.get('vrf_id') or '').strip()))
        _lock_scopes(conn, scopes)
        locked = _load_prefix_rows_for_batch(conn, prefix_ids, for_update=True)
        for pid in prefix_ids:
            prefix = locked.get(pid)
            if not prefix:
                raise ValueError(f'Selected Prefix not found: {pid}')
            before, exp = initial[pid], item_by_id[pid]
            if (
                str(prefix.get('tenant_id') or '').strip() != tenant_key
                or str(prefix.get('address_space_id') or '') != str(before.get('address_space_id') or '')
                or str(prefix.get('vrf_id') or '') != str(before.get('vrf_id') or '')
            ):
                raise ValueError(f'Prefix {pid} scope changed concurrently; refresh and retry')
            if str(prefix.get('updated_at') or '') != exp['expected_updated_at'] or int(prefix.get('revision') or 1) != exp['expected_revision']:
                raise ValueError(f'Prefix {pid} revision is stale; refresh and retry')
        target = conn.execute( 'SELECT id, security_tenant_id, name, kind, vrf_id, status, revision FROM ipam_address_spaces WHERE id = ? FOR UPDATE',  (norm_space,),).fetchone()
        if (
            not target or str(target['security_tenant_id'] or '') != tenant_key or str(target['status'] or '') != 'active'
            or int(target['revision'] or 1) != int(expected_target_revision)
            or str(target['vrf_id'] or '') != str(initial_target.get('vrf_id') or '')
        ):
            raise ValueError('Address space changed after preview; refresh and review the batch again')
        preview = _prefix_address_space_batch_preview(conn, prefix_ids, norm_space, security_tenant_id=tenant_key)
        if not preview['can_confirm']:
            first = preview['blockers'][0] if preview['blockers'] else {}
            lbl = f"{first.get('prefix')} · " if first.get('prefix') else ''
            raise ValueError(f"{lbl}{first.get('message') or 'Batch address-space mapping is blocked'}")
        target_space, now = dict(target), _utc_now()
        target_vrf = str(target_space.get('vrf_id') or '')
        preview_items = {i['prefix_id']: i for i in preview['items']}
        results = []
        for pid in sorted(prefix_ids):
            prefix = locked[pid]
            upd = conn.execute(
                "UPDATE prefixes SET address_space_id = ?, vrf_id = ?, updated_at = ?, revision = revision + 1 WHERE id = ? AND address_space_id IS NULL AND revision = ?",
                (norm_space, target_vrf or None, now, pid, int(prefix.get('revision') or 1)),
            )
            if int(getattr(upd, 'rowcount', 0) or 0) != 1:
                raise ValueError(f'Prefix {pid} changed after preview; refresh and retry')
            conn.execute(
                "UPDATE ip_addresses SET address_space_id = ?, vrf_id = ?, tenant_id = ?, site_id = ?, updated_at = ?, revision = revision + 1 WHERE subnet_id = ?",
                (norm_space, target_vrf, tenant_key, str(prefix.get('site_id') or ''), now, pid),
            )
            pool_upd = conn.execute(
                "UPDATE ipam_pools SET address_space_id = ?, updated_at = ?, revision = revision + 1 WHERE prefix_id = ? AND address_space_id IS NULL AND tenant_id = ?",
                (norm_space, now, pid, tenant_key),
            )
            mapped_pools = int(getattr(pool_upd, 'rowcount', 0) or 0)
            if mapped_pools != int(preview_items[pid]['impact'].get('pools_to_map') or 0):
                raise ValueError(f'Pool rows for Prefix {pid} changed after preview; refresh and retry')
            item_impact = {**(preview_items[pid].get('impact') or {}), 'pools_mapped': mapped_pools}
            result = {
                'ok': True, 'prefix_id': pid, 'address_space_id': norm_space,
                'address_space_name': target_space['name'], 'vrf_id': target_vrf or None, 'updated_at': now,
                'expected_revision': int(prefix.get('revision') or 1) + 1, 'impact': item_impact,
            }
            _audit_prefix_space(
                conn, audit_context, event_type='ipam.prefix.resolve_address_space',
                summary=f'Resolved address space for Prefix {pid} in batch', prefix_id=pid,
                target_name=str(prefix.get('prefix') or ''), before=prefix, after=result,
                details={'address_space_id': norm_space, 'batch_size': len(prefix_ids), 'impact': item_impact},
            )
            results.append(result)
        conn.commit()
        totals = {**(preview.get('totals') or {}), 'pools_mapped': sum(int(r['impact'].get('pools_mapped') or 0) for r in results)}
        return {
            'ok': True, 'updated': len(results), 'address_space_id': norm_space,
            'address_space_name': target_space['name'], 'vrf_id': target_vrf or None,
            'totals': totals, 'items': results,
        }
    except Exception as exc:
        conn.rollback()
        if getattr(exc, 'sqlstate', '') == '23505':
            raise ValueError('Batch address-space mapping conflicts with an existing Prefix/IP identity')
        raise
    finally:
        conn.close()
