"""Explicit logical groups for IPAM FHRP and Anycast resources."""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from core.interface_utils import normalize_interface_name
import database
from database import get_db_connection
from services.ipam_address_space_service import lock_ipam_scope
from services.ipam_service import ( _idempotency_replay,  _store_idempotency_response,  _write_ipam_audit,)
_DEFAULT_TENANT_ID = 'tenant-default'
_GROUP_TYPES = {'fhrp', 'anycast'}
_PROTOCOLS = {'hsrp', 'vrrp', 'anycast'}
_GROUP_SELECT = (
    "SELECT group_row.id, group_row.security_tenant_id, group_row.address_space_id, "
    "space.name AS address_space_name, group_row.group_type, group_row.protocol, "
    "group_row.group_id, group_row.address_family, group_row.display_name, "
    "group_row.status, group_row.revision, group_row.created_at, group_row.updated_at, "
    "space.security_tenant_id AS _address_space_tenant_id "
    "FROM ipam_fhrp_groups group_row JOIN ipam_address_spaces space ON space.id = group_row.address_space_id"
)

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _tenant(value: object) -> str:
    return str(value or '').strip() or _DEFAULT_TENANT_ID

def _stringify_timestamps(record: dict[str, Any], *fields: str) -> dict[str, Any]:
    for f in fields:
        if record.get(f) is not None:
            record[f] = str(record[f])
    return record

def _validate_group_protocol(group_type: str, protocol: str) -> None:
    gt, pr = str(group_type or '').strip().lower(), str(protocol or '').strip().lower()
    if gt not in _GROUP_TYPES or pr not in _PROTOCOLS:
        raise ValueError('Unsupported FHRP group type or protocol')
    if gt == 'fhrp' and pr not in {'hsrp', 'vrrp'}:
        raise ValueError('FHRP groups require the HSRP or VRRP protocol')
    if gt == 'anycast' and pr != 'anycast':
        raise ValueError('Anycast groups require protocol=anycast')

def _load_group(conn, group_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    suffix = ' WHERE group_row.id = ? FOR UPDATE OF group_row' if lock else ' WHERE group_row.id = ?'
    row = conn.execute(_GROUP_SELECT + suffix, (group_id,)).fetchone()
    return dict(row) if row else None

def _load_group_detail(conn, group_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    group = _load_group(conn, group_id, lock=lock)
    if not group:
        return None
    members = [dict(r) for r in conn.execute(
        """SELECT member.id, member.group_id, member.device_id, device.hostname AS device_name,
                  member.interface_id, member.interface_name, member.normalized_interface_name,
                  member.role, member.priority, member.status, member.revision,
                  member.created_at, member.updated_at,
                  COALESCE(NULLIF(btrim(device.tenant_id), ''), ?) AS _member_tenant_id,
                  device.site_id AS _site_id
             FROM ipam_fhrp_group_members member JOIN devices device ON device.id = member.device_id
            WHERE member.group_id = ? ORDER BY member.device_id, member.normalized_interface_name, member.id""",
        (_DEFAULT_TENANT_ID, group_id),
    ).fetchall()]
    vips = [dict(r) for r in conn.execute(
        """SELECT relation.id AS _relation_id, relation.group_id, relation.vip_id,
                  COALESCE(host(vip.address_inet), vip.address) AS address,
                  vip.vip_type, vip.status, vip.address_space_id,
                  COALESCE(NULLIF(btrim(vip.tenant_id), ''), ?) AS tenant_id,
                  vip.prefix_id, vip.revision, relation.created_at AS linked_at, prefix.site_id AS _site_id
             FROM ipam_fhrp_group_vips relation
             JOIN ipam_vips vip ON vip.id = relation.vip_id
             LEFT JOIN prefixes prefix ON prefix.id = vip.prefix_id
            WHERE relation.group_id = ? ORDER BY relation.vip_id""",
        (_DEFAULT_TENANT_ID, group_id),
    ).fetchall()]
    group['members'] = [_stringify_timestamps(m, 'created_at', 'updated_at') for m in members]
    group['vips'] = [_stringify_timestamps(v, 'linked_at') for v in vips]
    return _stringify_timestamps(group, 'created_at', 'updated_at')

def _replay_or_none(conn, *, tenant_id: str, operation: str, idempotency_key: str | None, payload: dict) -> dict | None:
    replay = _idempotency_replay(conn, tenant_id=tenant_id, operation=operation, idempotency_key=idempotency_key, payload=payload)
    if replay is not None:
        conn.commit()
        replay.pop('_idempotency_replay', None)
        return replay
    return None

def _assert_active_space(conn, address_space_id: str, security_tenant_id: str) -> dict:
    row = conn.execute( "SELECT id, security_tenant_id, name, status FROM ipam_address_spaces WHERE id = ? FOR UPDATE",  (address_space_id,),).fetchone()
    if not row:
        raise ValueError('Explicit IPAM address space not found')
    if _tenant(row['security_tenant_id']) != _tenant(security_tenant_id):
        raise ValueError('Address space does not belong to this security tenant')
    if str(row['status'] or '').strip().lower() != 'active':
        raise ValueError('FHRP groups require an active explicit address space')
    return dict(row)

def _advance_group_revision(conn, group_id: str, expected_revision: int, now: str) -> int:
    row = conn.execute(
        "UPDATE ipam_fhrp_groups SET revision = revision + 1, updated_at = ? WHERE id = ? AND revision = ? RETURNING revision",
        (now, group_id, expected_revision),
    ).fetchone()
    if not row:
        raise ValueError('FHRP group revision is stale; refresh and retry')
    return int(row['revision'])

def _assert_protocol_family_compatible(conn, *, group_id: str, protocol: str, address_family: int) -> None:
    for vip in conn.execute(
        """SELECT vip.vip_type, family(vip.address_inet) AS address_family, vip.address_inet
             FROM ipam_fhrp_group_vips relation JOIN ipam_vips vip ON vip.id = relation.vip_id
            WHERE relation.group_id = ? FOR UPDATE OF vip""",
        (group_id,),
    ).fetchall():
        if str(vip['vip_type'] or '').strip().lower() != protocol:
            raise ValueError('Existing VIP protocol does not match the target group protocol')
        if vip['address_inet'] is None or int(vip['address_family'] or 0) != int(address_family):
            raise ValueError('Existing VIP address family does not match the target group')

def _run_group_mutation(
    *,
    group_id: str,
    security_tenant_id: str,
    expected_revision: int,
    operation: str,
    resource_type: str,
    payload: dict,
    idempotency_key: str | None,
    audit_context: dict | None,
    fn: Callable[[Any, dict[str, Any], int], tuple[dict[str, Any], dict[str, Any]] | None],
    sqlstate_errors: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    norm_id, tenant_id = str(group_id or '').strip(), _tenant(security_tenant_id)
    conn = get_db_connection()
    try:
        initial = _load_group(conn, norm_id)
        if not initial:
            return _replay_or_none(conn, tenant_id=tenant_id, operation=operation, idempotency_key=idempotency_key, payload=payload)
        if _tenant(initial['security_tenant_id']) != tenant_id:
            raise ValueError('FHRP group not found in this security tenant')
        lock_ipam_scope(conn, security_tenant_id=tenant_id, address_space_id=str(initial['address_space_id']))
        group = _load_group(conn, norm_id, lock=True)
        if not group:
            return _replay_or_none(conn, tenant_id=tenant_id, operation=operation, idempotency_key=idempotency_key, payload=payload)
        if _tenant(group['security_tenant_id']) != tenant_id:
            raise ValueError('FHRP group not found in this security tenant')
        replay = _replay_or_none(conn, tenant_id=tenant_id, operation=operation, idempotency_key=idempotency_key, payload=payload)
        if replay is not None:
            return replay
        _assert_active_space(conn, str(group['address_space_id']), tenant_id)
        current_rev = int(group.get('revision') or 1)
        if current_rev != int(expected_revision):
            raise ValueError('FHRP group revision is stale; refresh and retry')
        outcome = fn(conn, group, current_rev)
        if outcome is None:
            conn.rollback()
            return None
        response, audit_kwargs = outcome
        _store_idempotency_response(
            conn, tenant_id=_tenant(group['security_tenant_id']), operation=operation,
            idempotency_key=idempotency_key, payload=payload, response=response, resource_type=resource_type,
        )
        _write_ipam_audit(conn, audit_context, event_type=operation, target_type=resource_type, **audit_kwargs)
        conn.commit()
        return response
    except Exception as exc:
        conn.rollback()
        if sqlstate_errors and (msg := sqlstate_errors.get(getattr(exc, 'sqlstate', ''))):
            raise ValueError(msg) from exc
        raise
    finally:
        conn.close()

def _query_one_scope(sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def list_fhrp_groups(
    *, security_tenant_id: str | None = None, address_space_id: str | None = None,
    allowed_address_space_ids: list[str] | set[str] | None = None, q: str = '', page: int = 1, page_size: int = 20,
) -> dict[str, Any]:
    sp, sps = max(int(page or 1), 1), min(max(int(page_size or 20), 1), 100)
    clauses, params = ['1 = 1'], []
    if security_tenant_id is not None:
        clauses.append('group_row.security_tenant_id = ?')
        params.append(_tenant(security_tenant_id))
    if address_space_id:
        clauses.append('group_row.address_space_id = ?')
        params.append(str(address_space_id).strip())
    if allowed_address_space_ids is not None:
        allowed = sorted({str(v).strip() for v in allowed_address_space_ids if str(v).strip()})
        if not allowed:
            return {'items': [], 'total': 0, 'page': sp, 'page_size': sps, 'total_pages': 1}
        clauses.append('group_row.address_space_id = ANY(?)')
        params.append(allowed)
    if norm_q := str(q or '').strip():
        pat = f'%{norm_q}%'
        if getattr(database, '_USE_PG', False):
            clauses.append("(COALESCE(group_row.group_id, '') ILIKE ? OR COALESCE(group_row.display_name, '') ILIKE ? OR COALESCE(space.name, '') ILIKE ?)")
        else:
            clauses.append("(LOWER(COALESCE(group_row.group_id, '')) LIKE LOWER(?) OR LOWER(COALESCE(group_row.display_name, '')) LIKE LOWER(?) OR LOWER(COALESCE(space.name, '')) LIKE LOWER(?))")
        params.extend((pat, pat, pat))
    where_sql = f" WHERE {' AND '.join(clauses)}"
    conn = get_db_connection()
    try:
        cnt = conn.execute(
            f"SELECT COUNT(*) AS total FROM ipam_fhrp_groups group_row JOIN ipam_address_spaces space ON space.id = group_row.address_space_id{where_sql}",
            tuple(params),
        ).fetchone()
        total = int(cnt['total'] or 0) if cnt else 0
        if total == 0:
            return {'items': [], 'total': 0, 'page': sp, 'page_size': sps, 'total_pages': 1}
        rows = conn.execute(
            _GROUP_SELECT + where_sql + ' ORDER BY group_row.address_space_id, group_row.protocol, group_row.group_id, group_row.id LIMIT ? OFFSET ?',
            tuple([*params, sps, (sp - 1) * sps]),
        ).fetchall()
        return {
            'items': [_stringify_timestamps(dict(r), 'created_at', 'updated_at') for r in rows],
            'total': total,
            'page': sp,
            'page_size': sps,
            'total_pages': max(1, (total + sps - 1) // sps),
        }
    finally:
        conn.close()

def get_fhrp_group(group_id: str) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        return _load_group_detail(conn, str(group_id or '').strip())
    finally:
        conn.close()

def get_fhrp_group_scope(group_id: str) -> dict[str, str] | None:
    return _query_one_scope(
        """SELECT g.security_tenant_id, g.address_space_id, s.security_tenant_id AS _address_space_tenant_id
             FROM ipam_fhrp_groups g JOIN ipam_address_spaces s ON s.id = g.address_space_id WHERE g.id = ?""",
        (str(group_id or '').strip(),),
    )

def get_fhrp_device_scope(device_id: str) -> dict[str, str | None] | None:
    return _query_one_scope(
        "SELECT COALESCE(NULLIF(btrim(tenant_id), ''), ?) AS tenant_id, site_id FROM devices WHERE id = ?",
        (_DEFAULT_TENANT_ID, str(device_id or '').strip()),
    )

def get_fhrp_member_scope(member_id: str) -> dict[str, str | None] | None:
    return _query_one_scope(
        """SELECT g.id AS group_id, g.security_tenant_id, g.address_space_id, d.id AS device_id,
                  COALESCE(NULLIF(btrim(d.tenant_id), ''), ?) AS device_tenant_id, d.site_id
             FROM ipam_fhrp_group_members m JOIN ipam_fhrp_groups g ON g.id = m.group_id
             JOIN devices d ON d.id = m.device_id WHERE m.id = ?""",
        (_DEFAULT_TENANT_ID, str(member_id or '').strip()),
    )

def get_fhrp_vip_scope(vip_id: str) -> dict[str, str | None] | None:
    return _query_one_scope(
        """SELECT v.address_space_id, COALESCE(NULLIF(btrim(v.tenant_id), ''), ?) AS tenant_id, p.site_id
             FROM ipam_vips v LEFT JOIN prefixes p ON p.id = v.prefix_id WHERE v.id = ?""",
        (_DEFAULT_TENANT_ID, str(vip_id or '').strip()),
    )

def create_fhrp_group(
    *, address_space_id: str, security_tenant_id: str, group_type: str, protocol: str,
    group_id: str, address_family: int, display_name: str = '', status: str = 'active',
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any]:
    nt, ns = _tenant(security_tenant_id), str(address_space_id or '').strip()
    ntype, nproto = str(group_type or '').strip().lower(), str(protocol or '').strip().lower()
    nlid, nfam = str(group_id or '').strip(), int(address_family)
    nname, nstat = str(display_name or '').strip(), str(status or 'active').strip().lower()
    _validate_group_protocol(ntype, nproto)
    if not ns or not nlid:
        raise ValueError('Explicit address space and local group id are required')
    if nfam not in {4, 6}:
        raise ValueError('FHRP address family must be 4 or 6')
    if nstat not in {'active', 'disabled'}:
        raise ValueError('FHRP group status must be active or disabled')
    payload = {'address_space_id': ns, 'group_type': ntype, 'protocol': nproto, 'group_id': nlid, 'address_family': nfam, 'display_name': nname, 'status': nstat}
    op = 'ipam.fhrp_group.create'
    conn = get_db_connection()
    try:
        lock_ipam_scope(conn, security_tenant_id=nt, address_space_id=ns)
        if (replay := _replay_or_none(conn, tenant_id=nt, operation=op, idempotency_key=idempotency_key, payload=payload)) is not None:
            return replay
        space = _assert_active_space(conn, ns, nt)
        now, rid = _now(), f'fhrp-{uuid.uuid4().hex}'
        conn.execute(
            """INSERT INTO ipam_fhrp_groups
               (id, security_tenant_id, address_space_id, group_type, protocol, group_id,
                address_family, display_name, status, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (rid, nt, ns, ntype, nproto, nlid, nfam, nname, nstat, now, now),
        )
        result = _load_group_detail(conn, rid) or {}
        _store_idempotency_response(conn, tenant_id=nt, operation=op, idempotency_key=idempotency_key, payload=payload, response=result, resource_type='ipam_fhrp_group')
        _write_ipam_audit(
            conn, audit_context, event_type=op, severity='info',
            summary=f'Created {nproto.upper()} group {nlid}', target_type='ipam_fhrp_group',
            target_id=rid, target_name=nname or nlid, after=result,
            details={'address_space_id': ns, 'address_space_name': space['name'], 'group_type': ntype, 'protocol': nproto, 'address_family': nfam},
        )
        conn.commit()
        return result
    except Exception as exc:
        conn.rollback()
        if getattr(exc, 'sqlstate', '') == '23505':
            raise ValueError('FHRP group identity already exists') from exc
        raise
    finally:
        conn.close()

def update_fhrp_group(
    group_id: str, *, security_tenant_id: str, expected_revision: int,
    idempotency_key: str | None = None, audit_context: dict | None = None, **fields,
) -> dict[str, Any] | None:
    nf = dict(fields)
    for k in ('group_type', 'protocol', 'group_id', 'status'):
        if k in nf and nf[k] is not None:
            nf[k] = str(nf[k]).strip().lower() if k != 'group_id' else str(nf[k]).strip()
    if 'display_name' in nf:
        nf['display_name'] = str(nf['display_name'] or '').strip()
    def _do(conn, group: dict, cur_rev: int):
        old = dict(group)
        ttype, tproto, tfam = nf.get('group_type', group['group_type']), nf.get('protocol', group['protocol']), nf.get('address_family', group['address_family'])
        _validate_group_protocol(str(ttype), str(tproto))
        if int(tfam) not in {4, 6}:
            raise ValueError('FHRP address family must be 4 or 6')
        if nf.get('status', group['status']) not in {'active', 'disabled'}:
            raise ValueError('FHRP group status must be active or disabled')
        if tproto != group['protocol'] or int(tfam) != int(group['address_family']):
            _assert_protocol_family_compatible(conn, group_id=group['id'], protocol=str(tproto), address_family=int(tfam))
        updates, params = [], []
        for fn in ('group_type', 'protocol', 'group_id', 'address_family', 'display_name', 'status'):
            if fn in nf:
                updates.append(f'{fn} = ?')
                params.append(int(nf[fn]) if fn == 'address_family' else nf[fn])
        if updates:
            updates.extend(('revision = revision + 1', 'updated_at = ?'))
            params.extend((_now(), group['id'], cur_rev))
            chg = conn.execute(f"UPDATE ipam_fhrp_groups SET {', '.join(updates)} WHERE id = ? AND revision = ?", tuple(params))
            if int(getattr(chg, 'rowcount', 0) or 0) != 1:
                raise ValueError('FHRP group revision is stale; refresh and retry')
        res = _load_group_detail(conn, group['id']) or {}
        return res, dict(
            severity='info', summary=f'Updated {group["protocol"].upper()} group {group["group_id"]}',
            target_id=group['id'], target_name=str(res.get('display_name') or res.get('group_id') or ''),
            before=old, after=res, details={'address_space_id': group['address_space_id']},
        )
    return _run_group_mutation(
        group_id=group_id, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.update', resource_type='ipam_fhrp_group',
        payload={'expected_revision': int(expected_revision), **nf},
        idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
        sqlstate_errors={'23505': 'FHRP group identity already exists'},
    )

def delete_fhrp_group(
    group_id: str, *, security_tenant_id: str, expected_revision: int,
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    nid = str(group_id or '').strip()
    def _do(conn, group: dict, cur_rev: int):
        before = _load_group_detail(conn, nid) or dict(group)
        if before.get('members') or before.get('vips'):
            raise ValueError('Cannot delete an FHRP group while members or VIP links remain')
        conn.execute('DELETE FROM ipam_fhrp_groups WHERE id = ? AND revision = ?', (nid, cur_rev))
        return {'ok': True, 'id': nid, 'revision': cur_rev}, dict(
            severity='warning', summary=f'Deleted {group["protocol"].upper()} group {group["group_id"]}',
            target_id=nid, target_name=str(group.get('display_name') or group['group_id']),
            before=before, details={'address_space_id': group['address_space_id']},
        )
    return _run_group_mutation(
        group_id=nid, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.delete', resource_type='ipam_fhrp_group',
        payload={'id': nid, 'expected_revision': int(expected_revision)},
        idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
        sqlstate_errors={'23503': 'Cannot delete an FHRP group while it is referenced'},
    )

def _resolve_member_interface(conn, *, device_id: str, interface_name: str, interface_id: str | None) -> tuple[dict, str]:
    norm = normalize_interface_name(interface_name)
    if not norm:
        raise ValueError('FHRP member interface name is required')
    matches = [
        dict(r) for r in conn.execute( "SELECT id, device_id, interface_name FROM interfaces WHERE device_id = ? ORDER BY id FOR SHARE", (device_id,),).fetchall()
        if normalize_interface_name(str(r['interface_name'] or '')) == norm
    ]
    if interface_id:
        sel = next((r for r in matches if str(r['id']) == interface_id), None)
        if sel is None:
            raise ValueError('Interface does not exist on the specified device or does not match its name')
        return sel, normalize_interface_name(str(sel['interface_name']))
    if not matches:
        raise ValueError('FHRP member interface does not exist on the specified device')
    if len(matches) > 1:
        raise ValueError('FHRP member interface name is ambiguous on the specified device')
    return matches[0], normalize_interface_name(str(matches[0]['interface_name']))

def add_fhrp_group_member(
    group_id: str, *, security_tenant_id: str, expected_revision: int, device_id: str,
    interface_name: str, interface_id: str | None = None, role: str | None = None,
    priority: int | None = None, status: str = 'active',
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    ndev, nif = str(device_id or '').strip(), str(interface_name or '').strip()
    nif_id, nrole, nstat = str(interface_id or '').strip() or None, str(role or '').strip() or None, str(status or 'active').strip().lower()
    if not ndev or not nif:
        raise ValueError('FHRP member device and interface are required')
    if nstat not in {'active', 'disabled'}:
        raise ValueError('FHRP member status must be active or disabled')
    if priority is not None and not 0 <= int(priority) <= 255:
        raise ValueError('FHRP member priority must be between 0 and 255')
    payload = {
        'expected_revision': int(expected_revision), 'device_id': ndev,
        'interface_name': normalize_interface_name(nif), 'interface_id': nif_id,
        'role': nrole, 'priority': int(priority) if priority is not None else None, 'status': nstat,
    }
    def _do(conn, group: dict, cur_rev: int):
        dev = conn.execute( "SELECT id, COALESCE(NULLIF(btrim(tenant_id), ''), ?) AS tenant_id FROM devices WHERE id = ? FOR SHARE",  (_DEFAULT_TENANT_ID, ndev),).fetchone()
        if not dev:
            raise ValueError('FHRP member device not found')
        if _tenant(dev['tenant_id']) != _tenant(group['security_tenant_id']):
            raise ValueError('FHRP member device does not belong to the group security tenant')
        iface, canon = _resolve_member_interface(conn, device_id=ndev, interface_name=nif, interface_id=nif_id)
        now, mid = _now(), f'fhrpm-{uuid.uuid4().hex}'
        _advance_group_revision(conn, group['id'], cur_rev, now)
        conn.execute(
            """INSERT INTO ipam_fhrp_group_members
               (id, group_id, device_id, interface_id, interface_name, normalized_interface_name,
                role, priority, status, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (mid, group['id'], ndev, nif_id, iface['interface_name'], canon, nrole,  int(priority) if priority is not None else None, nstat, now, now),
        )
        row = conn.execute(
            """SELECT m.id, m.group_id, m.device_id, d.hostname AS device_name, m.interface_id,
                      m.interface_name, m.normalized_interface_name, m.role, m.priority, m.status,
                      m.revision, m.created_at, m.updated_at
                 FROM ipam_fhrp_group_members m JOIN devices d ON d.id = m.device_id WHERE m.id = ?""",
            (mid,),
        ).fetchone()
        res = _stringify_timestamps(dict(row) if row else {'id': mid}, 'created_at', 'updated_at')
        res['group_revision'] = cur_rev + 1
        return res, dict(
            severity='info', summary=f'Added {canon} on {dev["id"]} to {group["protocol"].upper()} group',
            target_id=mid, target_name=canon, after=res, details={'group_id': group['id'], 'device_id': ndev},
        )
    return _run_group_mutation(
        group_id=group_id, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.member.add', resource_type='ipam_fhrp_group_member',
        payload=payload, idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
        sqlstate_errors={'23505': 'FHRP member interface is already registered in this group'},
    )

def remove_fhrp_group_member(
    group_id: str, member_id: str, *, security_tenant_id: str, expected_revision: int,
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    nmid = str(member_id or '').strip()
    def _do(conn, group: dict, cur_rev: int):
        member = conn.execute(
            "SELECT id, device_id, interface_name, normalized_interface_name FROM ipam_fhrp_group_members WHERE id = ? AND group_id = ? FOR UPDATE",
            (nmid, group['id']),
        ).fetchone()
        if not member:
            return None
        _advance_group_revision(conn, group['id'], cur_rev, _now())
        conn.execute('DELETE FROM ipam_fhrp_group_members WHERE id = ? AND group_id = ?', (nmid, group['id']))
        return {'ok': True, 'id': nmid, 'group_revision': cur_rev + 1}, dict(
            severity='warning', summary=f'Removed {member["normalized_interface_name"]} from {group["protocol"].upper()} group',
            target_id=nmid, target_name=member['interface_name'], before=dict(member),
            details={'group_id': group['id'], 'device_id': member['device_id']},
        )
    return _run_group_mutation(
        group_id=group_id, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.member.remove', resource_type='ipam_fhrp_group_member',
        payload={'id': nmid, 'expected_revision': int(expected_revision)},
        idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
    )

def _load_vip_for_group(conn, group: dict, vip_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT vip.id, vip.address, vip.address_inet, family(vip.address_inet) AS address_family,
                  vip.prefix_id, vip.address_space_id, vip.vip_type, vip.tenant_id, vip.status, vip.revision,
                  prefix.address_space_id AS prefix_address_space_id,
                  COALESCE(NULLIF(btrim(prefix.tenant_id), ''), ?) AS prefix_tenant_id,
                  COALESCE(NULLIF(btrim(vip.tenant_id), ''), ?) AS normalized_tenant_id
             FROM ipam_vips vip JOIN prefixes prefix ON prefix.id = vip.prefix_id
            WHERE vip.id = ? FOR UPDATE OF vip""",
        (_DEFAULT_TENANT_ID, _DEFAULT_TENANT_ID, vip_id),
    ).fetchone()
    if not row:
        raise ValueError('VIP not found')
    vip = dict(row)
    checks = (
        (not vip['address_space_id'] or not vip['prefix_id'] or vip['address_inet'] is None, 'FHRP groups can only link explicitly scoped IPAM VIPs'),
        (str(vip['address_space_id']) != str(group['address_space_id']), 'VIP and FHRP group must use the same address space'),
        (str(vip['prefix_address_space_id']) != str(group['address_space_id']), 'VIP Prefix and FHRP group must use the same address space'),
        (_tenant(vip['normalized_tenant_id']) != _tenant(group['security_tenant_id']), 'VIP and FHRP group must use the same security tenant'),
        (_tenant(vip['prefix_tenant_id']) != _tenant(group['security_tenant_id']), 'VIP Prefix and FHRP group must use the same security tenant'),
        (str(vip['vip_type'] or '').strip().lower() != str(group['protocol']).lower(), 'VIP protocol must match the FHRP group protocol'),
        (int(vip['address_family'] or 0) != int(group['address_family']), 'VIP address family must match the FHRP group address family'),
        (str(vip.get('status') or 'active').strip().lower() in {'released', 'deprecated', 'disabled'}, 'Inactive VIPs cannot be linked to an FHRP or Anycast group'),
    )
    for bad, msg in checks:
        if bad:
            raise ValueError(msg)
    return vip

def attach_fhrp_group_vip(
    group_id: str, *, security_tenant_id: str, expected_revision: int, vip_id: str,
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    nvid = str(vip_id or '').strip()
    def _do(conn, group: dict, cur_rev: int):
        vip = _load_vip_for_group(conn, group, nvid)
        if group['group_type'] == 'anycast' and conn.execute('SELECT 1 FROM ipam_fhrp_group_vips WHERE group_id = ? LIMIT 1 FOR UPDATE', (group['id'],)).fetchone():
            raise ValueError('Anycast groups use one formal IPAM VIP')
        if conn.execute('SELECT group_id FROM ipam_fhrp_group_vips WHERE vip_id = ? FOR UPDATE', (nvid,)).fetchone():
            raise ValueError('VIP is already linked to an FHRP or Anycast group')
        now, rel_id = _now(), f'fhrpv-{uuid.uuid4().hex}'
        _advance_group_revision(conn, group['id'], cur_rev, now)
        conn.execute("INSERT INTO ipam_fhrp_group_vips (id, group_id, vip_id, created_at) VALUES (?, ?, ?, ?)", (rel_id, group['id'], nvid, now))
        res = {'id': rel_id, 'group_id': group['id'], 'vip_id': nvid, 'address': str(vip['address']), 'vip_type': str(vip['vip_type']), 'group_revision': cur_rev + 1}
        return res, dict(
            severity='info', summary=f'Linked VIP {vip["address"]} to {group["protocol"].upper()} group',
            target_id=rel_id, target_name=str(vip['address']), after=res,
            details={'group_id': group['id'], 'vip_id': nvid, 'address_space_id': group['address_space_id']},
        )
    return _run_group_mutation(
        group_id=group_id, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.vip.attach', resource_type='ipam_fhrp_group_vip',
        payload={'expected_revision': int(expected_revision), 'vip_id': nvid},
        idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
        sqlstate_errors={'23505': 'VIP is already linked to an FHRP or Anycast group'},
    )

def detach_fhrp_group_vip(
    group_id: str, vip_id: str, *, security_tenant_id: str, expected_revision: int,
    idempotency_key: str | None = None, audit_context: dict | None = None,
) -> dict[str, Any] | None:
    nvid = str(vip_id or '').strip()
    def _do(conn, group: dict, cur_rev: int):
        rel = conn.execute(
            """SELECT r.id, r.group_id, r.vip_id, v.address, v.vip_type
                 FROM ipam_fhrp_group_vips r JOIN ipam_vips v ON v.id = r.vip_id
                WHERE r.group_id = ? AND r.vip_id = ? FOR UPDATE OF r""",
            (group['id'], nvid),
        ).fetchone()
        if not rel:
            return None
        _advance_group_revision(conn, group['id'], cur_rev, _now())
        conn.execute('DELETE FROM ipam_fhrp_group_vips WHERE id = ?', (rel['id'],))
        return {'ok': True, 'group_id': group['id'], 'vip_id': nvid, 'group_revision': cur_rev + 1}, dict(
            severity='warning', summary=f'Unlinked VIP {rel["address"]} from {group["protocol"].upper()} group',
            target_id=str(rel['id']), target_name=str(rel['address']), before=dict(rel),
            details={'group_id': group['id'], 'vip_id': nvid},
        )
    return _run_group_mutation(
        group_id=group_id, security_tenant_id=security_tenant_id, expected_revision=expected_revision,
        operation='ipam.fhrp_group.vip.detach', resource_type='ipam_fhrp_group_vip',
        payload={'expected_revision': int(expected_revision), 'vip_id': nvid},
        idempotency_key=idempotency_key, audit_context=audit_context, fn=_do,
    )
