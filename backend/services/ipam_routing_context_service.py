"""Explicit mappings from a device's local routing contexts to IPAM spaces."""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services.audit_service import log_audit_event
_DEFAULT_TENANT_ID = 'tenant-default'
_ROUTING_CONTEXT_SELECT = (
    "SELECT context.id, context.device_id, device.hostname AS device_name, "
    "context.context_source, context.context_type, context.local_context_key, "
    "context.local_context_name, context.address_space_id, space.name AS address_space_name, "
    "space.kind AS address_space_kind, space.vrf_id, context.status, context.revision, "
    "context.last_verified_at, context.created_at, context.updated_at, "
    "COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') AS _security_tenant_id, "
    "space.security_tenant_id AS _address_space_tenant_id, device.site_id AS _site_id "
    "FROM ipam_device_routing_contexts context "
    "JOIN devices device ON device.id = context.device_id "
    "JOIN ipam_address_spaces space ON space.id = context.address_space_id"
)

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _tenant_key(value: object) -> str:
    return str(value or '').strip() or _DEFAULT_TENANT_ID

def _load_context(conn, context_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    sql = _ROUTING_CONTEXT_SELECT + ' WHERE context.id = ?' + (' FOR UPDATE OF context' if lock else '')
    row = conn.execute(sql, (context_id,)).fetchone()
    return dict(row) if row else None

def get_routing_context_device_scope(device_id: str) -> dict[str, str | None] | None:
    nid = str(device_id or '').strip()
    if not nid:
        return None
    conn = get_db_connection()
    try:
        row = conn.execute( "SELECT COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') AS tenant_id, site_id FROM devices WHERE id = ?",  (nid,),).fetchone()
        return {'tenant_id': str(row['tenant_id'] or _DEFAULT_TENANT_ID), 'site_id': row['site_id']} if row else None
    finally:
        conn.close()

def get_routing_context_scope(context_id: str) -> dict[str, str | None] | None:
    nid = str(context_id or '').strip()
    if not nid:
        return None
    conn = get_db_connection()
    try:
        row = conn.execute(
            """SELECT COALESCE(NULLIF(btrim(d.tenant_id), ''), 'tenant-default') AS tenant_id,
                      d.site_id, c.address_space_id
                 FROM ipam_device_routing_contexts c JOIN devices d ON d.id = c.device_id
                WHERE c.id = ?""",
            (nid,),
        ).fetchone()
        return {'tenant_id': str(row['tenant_id'] or _DEFAULT_TENANT_ID), 'site_id': row['site_id'], 'address_space_id': row['address_space_id']} if row else None
    finally:
        conn.close()

def list_device_routing_contexts(*, device_id: str | None = None, security_tenant_id: str | None = None) -> list[dict[str, Any]]:
    sql, params = _ROUTING_CONTEXT_SELECT + ' WHERE 1 = 1', []
    if device_id:
        sql += ' AND context.device_id = ?'
        params.append(str(device_id).strip())
    if security_tenant_id is not None:
        sql += " AND COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') = ?"
        params.append(_tenant_key(security_tenant_id))
    sql += ' ORDER BY device.hostname, context.context_source, context.context_type, context.local_context_key'
    conn = get_db_connection()
    try:
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    finally:
        conn.close()

def _existing_tables(conn, names: tuple[str, ...]) -> set[str]:
    rows = conn.execute( "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ANY(?)",  (list(names),),).fetchall()
    return {str(r[0]) for r in rows}

def list_device_routing_context_candidates(*, device_id: str, security_tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Aggregate discovered routing contexts from latest successful snapshots for a device."""
    nid = str(device_id or '').strip()
    if not nid:
        return []
    conn = get_db_connection()
    try:
        dev = conn.execute( "SELECT id, hostname, COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') AS tenant_id, site_id FROM devices WHERE id = ?",  (nid,),).fetchone()
        if not dev:
            return []
        dev_tenant = str(dev['tenant_id'] or _DEFAULT_TENANT_ID)
        if security_tenant_id is not None and dev_tenant != _tenant_key(security_tenant_id):
            return []
        mappings_by_key = {
            (str(r['context_source'] or '').strip().lower(), str(r['context_type'] or '').strip().lower(), str(r['local_context_key'] or '').strip()): dict(r)
            for r in conn.execute(_ROUTING_CONTEXT_SELECT + ' WHERE context.device_id = ?', (nid,)).fetchall()
        }
        buckets: dict[tuple[str, str, str], dict[str, Any]] = {}
        def _merge(src: Any, ctype: Any, ckey: Any, cname: Any, domain: str, count: int, obs_at: Any, cov: str = 'complete') -> None:
            s = str(src or '').strip().lower()
            if s not in {'cli', 'snmp'}:
                return
            t, k, n, ts = str(ctype or '').strip().lower() or 'unknown', str(ckey or '').strip(), str(cname or '').strip(), str(obs_at) if obs_at else ''
            b = buckets.setdefault((s, t, k), {
                'device_id': nid, 'device_name': str(dev['hostname'] or nid), 'context_source': s,
                'context_type': t, 'local_context_key': k, 'local_context_name': n,
                'sources': set(), 'observation_count': 0, 'last_observed_at': ts or None, 'coverage_status': cov or 'complete',
            })
            b['sources'].add(domain)
            b['observation_count'] += int(count or 0)
            if n and not b['local_context_name']:
                b['local_context_name'] = n
            if ts and (not b['last_observed_at'] or ts > str(b['last_observed_at'])):
                b['last_observed_at'] = ts
            if cov and cov != 'complete':
                b['coverage_status'] = cov
        present = _existing_tables(conn, ('ipam_current_endpoint_observations', 'ipam_endpoint_collection_states', 'cmdb_device_interface_address_observations', 'cmdb_collection_snapshots'))
        if {'ipam_current_endpoint_observations', 'ipam_endpoint_collection_states'} <= present:
            for r in conn.execute(
                """SELECT obs.observation_source, obs.context_source, obs.context_type, obs.local_context_key,
                          MAX(obs.local_context_name) AS local_context_name, COUNT(*) AS obs_count,
                          MAX(obs.observed_at)::text AS last_observed_at, MAX(state.latest_status) AS latest_status
                     FROM ipam_current_endpoint_observations obs
                     JOIN ipam_endpoint_collection_states state ON state.device_id = obs.source_device_id
                      AND state.observation_source = obs.observation_source AND state.context_source = obs.context_source
                      AND state.context_type = obs.context_type AND state.local_context_key = obs.local_context_key
                      AND state.last_success_generation = obs.generation
                    WHERE obs.source_device_id = ?
                    GROUP BY obs.observation_source, obs.context_source, obs.context_type, obs.local_context_key""",
                (nid,),
            ).fetchall():
                _merge(r['context_source'], r['context_type'], r['local_context_key'], r['local_context_name'],
                       str(r['observation_source'] or 'arp'), int(r['obs_count'] or 0), r['last_observed_at'], str(r['latest_status'] or 'complete'))
        if {'cmdb_device_interface_address_observations', 'cmdb_collection_snapshots'} <= present:
            for r in conn.execute(
                """SELECT obs.context_source, obs.context_type, obs.local_context_key,
                          MAX(obs.local_context_name) AS local_context_name, COUNT(*) AS obs_count,
                          MAX(obs.observed_at)::text AS last_observed_at
                     FROM cmdb_device_interface_address_observations obs
                     JOIN cmdb_collection_snapshots snap ON snap.device_id = obs.device_id
                      AND snap.domain = 'interface_inventory' AND snap.successful_generation = obs.generation
                    WHERE obs.device_id = ?
                    GROUP BY obs.context_source, obs.context_type, obs.local_context_key""",
                (nid,),
            ).fetchall():
                _merge(r['context_source'], r['context_type'], r['local_context_key'], r['local_context_name'],
                       'interface_inventory', int(r['obs_count'] or 0), r['last_observed_at'])
        out = []
        for bkey, b in sorted(buckets.items()):
            ctype, ckey = b['context_type'], b['local_context_key']
            can_confirm = ctype in {'global', 'vrf'} and bool(ckey)
            ex = mappings_by_key.get(bkey)
            status = ('mapped' if str(ex.get('status') or '') == 'active' else 'disabled') if ex else ('pending' if can_confirm else 'unknown_context')
            out.append({
                'device_id': b['device_id'], 'security_tenant_id': dev_tenant, 'device_name': b['device_name'],
                'context_source': b['context_source'], 'context_type': ctype, 'local_context_key': ckey,
                'local_context_name': b['local_context_name'] or ('默认路由表' if ctype == 'global' else ckey),
                'sources': sorted(b['sources']), 'observation_count': b['observation_count'],
                'last_observed_at': b['last_observed_at'], 'coverage_status': b['coverage_status'],
                'can_confirm': can_confirm, 'mapping_status': status,
                'mapping_id': str(ex['id']) if ex else None,
                'mapping_revision': int(ex['revision']) if ex else None,
                'address_space_id': str(ex['address_space_id']) if ex else None,
                'address_space_name': str(ex['address_space_name']) if ex else None,
                'address_space_kind': str(ex['address_space_kind']) if ex else None,
            })
        return out
    finally:
        conn.close()

def _locked_device(conn, device_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, hostname, COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') AS tenant_id, site_id FROM devices WHERE id = ? FOR UPDATE",
        (device_id,),
    ).fetchone()
    return dict(row) if row else None

def _locked_address_space(conn, address_space_id: str, *, security_tenant_id: str, context_type: str) -> dict[str, Any]:
    row = conn.execute( "SELECT id, security_tenant_id, name, kind, vrf_id, status FROM ipam_address_spaces WHERE id = ? FOR UPDATE",  (address_space_id,),).fetchone()
    if not row or str(row['security_tenant_id'] or '').strip() != security_tenant_id:
        raise ValueError('Address space not found in this security tenant')
    if str(row['status'] or '').strip() != 'active':
        raise ValueError('Address space is not active')
    expected = 'vrf' if context_type == 'vrf' else 'global'
    if str(row['kind'] or '').strip() != expected:
        raise ValueError(f'{context_type} context must map to an address space of kind {expected}')
    return dict(row)

def _write_audit(conn, audit_context: dict | None, *, event_type: str, context: dict[str, Any], before: dict[str, Any] | None = None) -> None:
    if not audit_context:
        return
    keys = ('device_id', 'context_source', 'context_type', 'local_context_key', 'local_context_name', 'address_space_id', 'status', 'revision')
    log_audit_event(
        event_type=event_type, category='ipam', severity='info', status='success',
        summary=f"{event_type.rsplit('.', 1)[-1].capitalize()} routing context {context['local_context_key']} on {context['device_name']}",
        actor_id=audit_context.get('actor_id'), actor_username=audit_context.get('actor_username'),
        actor_role=audit_context.get('actor_role'), request_id=audit_context.get('request_id'),
        target_type='ipam_device_routing_context', target_id=context['id'],
        target_name=f"{context['device_name']}:{context['local_context_key']}", device_id=context['device_id'],
        before=before, after={k: context[k] for k in keys},
        details={'address_space_id': context['address_space_id']}, conn=conn,
    )

def create_device_routing_context(
    *, device_id: str, context_source: str, context_type: str, local_context_key: str,
    local_context_name: str = '', address_space_id: str, security_tenant_id: str, audit_context: dict | None = None,
) -> dict[str, Any]:
    ndev, nsrc, ntype = str(device_id or '').strip(), str(context_source or '').strip().lower(), str(context_type or '').strip().lower()
    nkey, nname, nspace, tenant = str(local_context_key or '').strip(), str(local_context_name or '').strip(), str(address_space_id or '').strip(), _tenant_key(security_tenant_id)
    if not ndev or not nkey or not nspace or not tenant:
        raise ValueError('Device, local context key, address space and security tenant are required')
    if nsrc not in {'cli', 'snmp'}:
        raise ValueError('context_source must be cli or snmp')
    if ntype not in {'vrf', 'global'}:
        raise ValueError('context_type must be vrf or global')
    conn = get_db_connection()
    try:
        dev = _locked_device(conn, ndev)
        if not dev or str(dev['tenant_id'] or '') != tenant:
            raise ValueError('Device not found in this security tenant')
        _locked_address_space(conn, nspace, security_tenant_id=tenant, context_type=ntype)
        now, cid = _utc_now(), str(uuid.uuid4())
        conn.execute(
            """INSERT INTO ipam_device_routing_contexts
               (id, device_id, context_source, context_type, local_context_key, local_context_name,
                address_space_id, status, revision, last_verified_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'active', 1, NULL, ?, ?)""",
            (cid, ndev, nsrc, ntype, nkey, nname, nspace, now, now),
        )
        ctx = _load_context(conn, cid)
        if not ctx:
            raise RuntimeError('Created routing-context mapping could not be loaded')
        _write_audit(conn, audit_context, event_type='ipam.device_routing_context.create', context=ctx)
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return ctx
    except Exception as exc:
        conn.rollback()
        if (getattr(exc, 'pgcode', '') or getattr(exc, 'sqlstate', '')) == '23505':
            raise ValueError('A mapping already exists for this device-local context') from exc
        raise
    finally:
        conn.close()

def update_device_routing_context(
    context_id: str, *, expected_revision: int, security_tenant_id: str,
    address_space_id: str | None = None, local_context_name: str | None = None, status: str | None = None,
    update_local_context_name: bool = False, update_status: bool = False, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    nid = str(context_id or '').strip()
    if not nid:
        return None
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
        raise ValueError('expected_revision must be a positive integer')
    tenant = _tenant_key(security_tenant_id)
    nspace = None if address_space_id is None else str(address_space_id).strip()
    if address_space_id is not None and not nspace:
        raise ValueError('address_space_id must not be empty')
    nname = None if not update_local_context_name else str(local_context_name or '').strip()
    nstat = None if not update_status else str(status or '').strip().lower()
    if nstat is not None and nstat not in {'active', 'disabled'}:
        raise ValueError('status must be active or disabled')
    if nspace is None and nname is None and nstat is None:
        raise ValueError('At least one routing-context field must be updated')
    conn = get_db_connection()
    try:
        initial = _load_context(conn, nid)
        if not initial:
            return None
        dev = _locked_device(conn, str(initial['device_id']))
        if not dev or str(dev['tenant_id'] or '') != tenant:
            raise ValueError('Device not found in this security tenant')
        cur = _load_context(conn, nid, lock=True)
        if not cur or str(cur['device_id']) != str(initial['device_id']):
            return None
        if str(cur['_security_tenant_id'] or '') != tenant:
            raise ValueError('Routing-context mapping not found in this security tenant')
        if int(cur['revision'] or 0) != expected_revision:
            raise ValueError('Routing-context revision is stale; refresh and retry')
        _locked_address_space(conn, nspace or str(cur['address_space_id']), security_tenant_id=tenant, context_type=str(cur['context_type']))
        assigns, vals = [], []
        if nspace is not None:
            assigns.append('address_space_id = ?')
            vals.append(nspace)
        if update_local_context_name:
            assigns.append('local_context_name = ?')
            vals.append(nname or '')
        if update_status:
            assigns.append('status = ?')
            vals.append(nstat)
        assigns.extend(['revision = revision + 1', 'updated_at = ?'])
        vals.extend([_utc_now(), nid, expected_revision])
        c = conn.execute(f"UPDATE ipam_device_routing_contexts SET {', '.join(assigns)} WHERE id = ? AND revision = ?", tuple(vals))
        if int(getattr(c, 'rowcount', 0) or 0) != 1:
            raise ValueError('Routing-context revision is stale; refresh and retry')
        updated = _load_context(conn, nid)
        if not updated:
            raise RuntimeError('Updated routing-context mapping could not be loaded')
        before = {k: cur.get(k) for k in ('device_id', 'context_source', 'context_type', 'local_context_key', 'local_context_name', 'address_space_id', 'status', 'revision')}
        _write_audit(conn, audit_context, event_type='ipam.device_routing_context.update', context=updated, before=before)
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
