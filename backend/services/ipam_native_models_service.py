"""NetBox-aligned IPAM native models: VLAN Groups, Route Targets, RIRs, Aggregates, and ASNs."""
from __future__ import annotations
import ipaddress
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from database.core import execute_values_batch
_DEFAULT_TENANT = 'tenant-default'
_RT_PATTERN = re.compile(r'^[A-Za-z0-9._-]+:[0-9]+$')
_VLG_COLS = 'id, name, slug, scope_type, scope_id, min_vid, max_vid, description, tenant_id, created_at, updated_at'
_RT_COLS = 'id, name, description, tenant_id, created_at, updated_at'
_RIR_COLS = 'id, name, slug, is_private, description, tenant_id, created_at, updated_at'
_AGG_SELECT = (
    'SELECT a.id, a.prefix, a.ip_version, a.rir_id, r.name AS rir_name, '
    'a.date_added, a.description, a.tenant_id, a.created_at, a.updated_at '
    'FROM ipam_aggregates a JOIN ipam_rirs r ON r.id = a.rir_id'
)
_ASN_SELECT = (
    'SELECT n.id, n.asn, n.rir_id, n.site_id, n.description, n.tenant_id, '
    'n.created_at, n.updated_at, r.name AS rir_name, s.site_name '
    'FROM ipam_asns n JOIN ipam_rirs r ON r.id = n.rir_id LEFT JOIN sites s ON s.id = n.site_id'
)
_VLAN_COLS = ( 'id, vlan_id, name, site_id, status, tenant_id, vlan_group_id, '  'discovery_source, first_discovered_at, last_discovered_at, discovery_run_id')

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _tenant(value: str | None) -> str:
    return str(value or '').strip() or _DEFAULT_TENANT

def _slugify(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', str(name or '').strip().lower()).strip('-') or 'item'

def _delete_tenant_row(table: str, row_id: str, tenant_id: str, *, before_delete=None) -> bool:
    eff_tenant = _tenant(tenant_id)
    conn = get_db_connection()
    try:
        if not conn.execute(f'SELECT id FROM {table} WHERE id = ? AND tenant_id = ?', (row_id, eff_tenant)).fetchone():
            return False
        if before_delete is not None:
            before_delete(conn, row_id)
        conn.execute(f'DELETE FROM {table} WHERE id = ?', (row_id,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _check_site_in_tenant(conn, site_id: str, eff_tenant: str, msg: str) -> None:
    site = conn.execute( "SELECT id, COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM sites WHERE id = ?",  (site_id,),).fetchone()
    if not site or str(site['tenant_id']) != eff_tenant:
        raise ValueError(msg)
# ── VLAN Groups ───────────────────────────────────────────────────────────────

def list_vlan_groups(*, tenant_id: str | None = None, scope_id: str = '') -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        clauses, params = ['1 = 1'], []
        if tenant_id:
            clauses.append('g.tenant_id = ?')
            params.append(_tenant(tenant_id))
        if clean_scope_id := str(scope_id or '').strip():
            clauses.append('g.scope_id = ?')
            params.append(clean_scope_id)
        cols = ', '.join(f'g.{c.strip()}' for c in _VLG_COLS.split(','))
        rows = conn.execute(
            f"""SELECT {cols}, COALESCE(vc.vlan_count, 0) AS vlan_count
                  FROM ipam_vlan_groups g
                  LEFT JOIN (
                      SELECT vlan_group_id, COUNT(*) AS vlan_count
                        FROM vlans
                       WHERE vlan_group_id IS NOT NULL
                       GROUP BY vlan_group_id
                  ) vc ON vc.vlan_group_id = g.id
                 WHERE {' AND '.join(clauses)}
                 ORDER BY g.name""",
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def create_vlan_group(
    *, name: str, scope_type: str = '', scope_id: str = '',
    min_vid: int = 1, max_vid: int = 4094, description: str = '', tenant_id: str = _DEFAULT_TENANT,
) -> dict[str, Any]:
    clean_name = str(name or '').strip()
    if not clean_name:
        raise ValueError('VLAN Group name is required')
    clean_scope_type = str(scope_type or '').strip().lower()
    clean_scope_id = str(scope_id or '').strip()
    if clean_scope_type not in {'', 'site'}:
        raise ValueError('scope_type must be empty or site')
    if clean_scope_type == 'site' and not clean_scope_id:
        raise ValueError('scope_id is required when scope_type is site')
    if not (1 <= int(min_vid) <= int(max_vid) <= 4094):
        raise ValueError('VID range must satisfy 1 <= min_vid <= max_vid <= 4094')
    eff_tenant, now, gid = _tenant(tenant_id), _utc_now(), f"vlg-{uuid.uuid4().hex[:12]}"
    conn = get_db_connection()
    try:
        if clean_scope_type == 'site':
            _check_site_in_tenant(conn, clean_scope_id, eff_tenant, 'Scoped site not found in this security tenant')
        if conn.execute( 'SELECT id FROM ipam_vlan_groups WHERE tenant_id = ? AND lower(name) = lower(?)',  (eff_tenant, clean_name),).fetchone():
            raise ValueError(f'VLAN Group {clean_name} already exists')
        conn.execute(
            f"INSERT INTO ipam_vlan_groups ({_VLG_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gid, clean_name, _slugify(clean_name), clean_scope_type, clean_scope_id,  int(min_vid), int(max_vid), str(description or '').strip(), eff_tenant, now, now),
        )
        conn.commit()
        return dict(conn.execute(f'SELECT {_VLG_COLS} FROM ipam_vlan_groups WHERE id = ?', (gid,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def assign_vlan_to_group(vlan_pk: str, group_id: str | None, *, tenant_id: str = _DEFAULT_TENANT) -> dict[str, Any]:
    eff_tenant = _tenant(tenant_id)
    conn = get_db_connection()
    try:
        vlan = conn.execute(f'SELECT {_VLAN_COLS} FROM vlans WHERE id = ?', (vlan_pk,)).fetchone()
        if not vlan or _tenant(vlan['tenant_id']) != eff_tenant:
            raise LookupError(f'VLAN not found: {vlan_pk}')
        if group_id:
            group = conn.execute(f'SELECT {_VLG_COLS} FROM ipam_vlan_groups WHERE id = ?', (group_id,)).fetchone()
            if not group or _tenant(group['tenant_id']) != eff_tenant:
                raise ValueError(f'VLAN Group not found: {group_id}')
            vid = int(vlan['vlan_id'])
            if not (int(group['min_vid']) <= vid <= int(group['max_vid'])):
                raise ValueError(f"VLAN {vid} is outside VLAN Group {group['name']} range ({group['min_vid']}-{group['max_vid']})")
            if group['scope_type'] == 'site' and str(vlan['site_id'] or '') and str(vlan['site_id']) != str(group['scope_id']):
                raise ValueError('VLAN site does not match the VLAN Group site scope')
            if conn.execute( 'SELECT id FROM vlans WHERE vlan_group_id = ? AND vlan_id = ? AND id <> ?',  (group_id, vid, vlan_pk),).fetchone():
                raise ValueError(f'VLAN {vid} already exists in VLAN Group {group["name"]}')
        conn.execute('UPDATE vlans SET vlan_group_id = ? WHERE id = ?', (group_id or None, vlan_pk))
        conn.commit()
        return dict(conn.execute(f'SELECT {_VLAN_COLS} FROM vlans WHERE id = ?', (vlan_pk,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_vlan_group(group_id: str, *, tenant_id: str = _DEFAULT_TENANT) -> bool:
    return _delete_tenant_row('ipam_vlan_groups', group_id, tenant_id)
# ── Route Targets & VRF import/export ─────────────────────────────────────────

def list_route_targets(*, tenant_id: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        sql = f'SELECT {_RT_COLS} FROM ipam_route_targets' + (' WHERE tenant_id = ?' if tenant_id else '') + ' ORDER BY name'
        rows = conn.execute(sql, (_tenant(tenant_id),) if tenant_id else ()).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def create_route_target(*, name: str, description: str = '', tenant_id: str = _DEFAULT_TENANT) -> dict[str, Any]:
    clean_name = str(name or '').strip()
    if not clean_name or not _RT_PATTERN.match(clean_name):
        raise ValueError('Route Target must follow ASN:nn or IP:nn format (e.g. 65001:100)')
    eff_tenant, now, rt_id = _tenant(tenant_id), _utc_now(), f"rt-{uuid.uuid4().hex[:12]}"
    conn = get_db_connection()
    try:
        if conn.execute( 'SELECT id FROM ipam_route_targets WHERE tenant_id = ? AND lower(name) = lower(?)',  (eff_tenant, clean_name),).fetchone():
            raise ValueError(f'Route Target {clean_name} already exists')
        conn.execute( f"INSERT INTO ipam_route_targets ({_RT_COLS}) VALUES (?, ?, ?, ?, ?, ?)",  (rt_id, clean_name, str(description or '').strip(), eff_tenant, now, now),)
        conn.commit()
        return dict(conn.execute(f'SELECT {_RT_COLS} FROM ipam_route_targets WHERE id = ?', (rt_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_route_target(rt_id: str, *, tenant_id: str = _DEFAULT_TENANT) -> bool:
    return _delete_tenant_row('ipam_route_targets', rt_id, tenant_id)

def get_vrf_route_targets(vrf_id: str, *, tenant_id: str | None = None) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        vrf = conn.execute('SELECT id, vrf_name, tenant_id FROM vrfs WHERE id = ?', (vrf_id,)).fetchone()
        if not vrf or (tenant_id is not None and _tenant(vrf['tenant_id']) != _tenant(tenant_id)):
            raise LookupError(f'VRF not found: {vrf_id}')
        rows = conn.execute(
            """SELECT link.direction, rt.id, rt.name, rt.description
                 FROM ipam_vrf_route_targets link
                 JOIN ipam_route_targets rt ON rt.id = link.route_target_id
                WHERE link.vrf_id = ? ORDER BY link.direction, rt.name""",
            (vrf_id,),
        ).fetchall()
        return {
            'vrf_id': vrf_id,
            'vrf_name': vrf['vrf_name'],
            'import_targets': [dict(r) for r in rows if r['direction'] == 'import'],
            'export_targets': [dict(r) for r in rows if r['direction'] == 'export'],
        }
    finally:
        conn.close()

def set_vrf_route_targets( vrf_id: str, *, import_target_ids: list[str], export_target_ids: list[str], tenant_id: str = _DEFAULT_TENANT,) -> dict[str, Any]:
    eff_tenant = _tenant(tenant_id)
    imp_ids = sorted({str(x).strip() for x in (import_target_ids or []) if str(x).strip()})
    exp_ids = sorted({str(x).strip() for x in (export_target_ids or []) if str(x).strip()})
    all_ids = sorted(set(imp_ids) | set(exp_ids))
    conn = get_db_connection()
    try:
        vrf = conn.execute('SELECT id, vrf_name, tenant_id FROM vrfs WHERE id = ?', (vrf_id,)).fetchone()
        if not vrf or _tenant(vrf['tenant_id']) != eff_tenant:
            raise LookupError(f'VRF not found: {vrf_id}')
        if all_ids:
            found = conn.execute( 'SELECT id FROM ipam_route_targets WHERE tenant_id = ? AND id = ANY(?)',  (eff_tenant, all_ids),).fetchall()
            if len(found) != len(all_ids):
                raise ValueError('One or more Route Targets do not exist in this security tenant')
        now = _utc_now()
        conn.execute('DELETE FROM ipam_vrf_route_targets WHERE vrf_id = ?', (vrf_id,))
        link_rows = [ *((vrf_id, rt_id, 'import', now) for rt_id in imp_ids),  *((vrf_id, rt_id, 'export', now) for rt_id in exp_ids),]
        if link_rows:
            execute_values_batch( conn,  'INSERT INTO ipam_vrf_route_targets (vrf_id, route_target_id, direction, created_at) VALUES %s',  link_rows,)
        rows = conn.execute(
            """SELECT link.direction, rt.id, rt.name, rt.description
                 FROM ipam_vrf_route_targets link
                 JOIN ipam_route_targets rt ON rt.id = link.route_target_id
                WHERE link.vrf_id = ? ORDER BY link.direction, rt.name""",
            (vrf_id,),
        ).fetchall()
        conn.commit()
        return {
            'vrf_id': vrf_id,
            'vrf_name': vrf['vrf_name'],
            'import_targets': [dict(r) for r in rows if r['direction'] == 'import'],
            'export_targets': [dict(r) for r in rows if r['direction'] == 'export'],
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
# ── RIRs, Aggregates & ASNs ───────────────────────────────────────────────────

def list_rirs(*, tenant_id: str | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        cols = ', '.join(f'r.{c.strip()}' for c in _RIR_COLS.split(','))
        where = ' WHERE r.tenant_id = ?' if tenant_id else ''
        rows = conn.execute(
            f"""SELECT {cols},
                       COALESCE(ac.aggregate_count, 0) AS aggregate_count,
                       COALESCE(nc.asn_count, 0) AS asn_count
                  FROM ipam_rirs r
                  LEFT JOIN (
                      SELECT rir_id, COUNT(*) AS aggregate_count
                        FROM ipam_aggregates
                       GROUP BY rir_id
                  ) ac ON ac.rir_id = r.id
                  LEFT JOIN (
                      SELECT rir_id, COUNT(*) AS asn_count
                        FROM ipam_asns
                       GROUP BY rir_id
                  ) nc ON nc.rir_id = r.id{where} ORDER BY r.name""",
            (_tenant(tenant_id),) if tenant_id else (),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def create_rir(*, name: str, is_private: bool = False, description: str = '', tenant_id: str = _DEFAULT_TENANT) -> dict[str, Any]:
    clean_name = str(name or '').strip()
    if not clean_name:
        raise ValueError('RIR name is required')
    eff_tenant, now, rir_id = _tenant(tenant_id), _utc_now(), f"rir-{uuid.uuid4().hex[:12]}"
    conn = get_db_connection()
    try:
        if conn.execute( 'SELECT id FROM ipam_rirs WHERE tenant_id = ? AND lower(name) = lower(?)',  (eff_tenant, clean_name),).fetchone():
            raise ValueError(f'RIR {clean_name} already exists')
        conn.execute(
            f"INSERT INTO ipam_rirs ({_RIR_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (rir_id, clean_name, _slugify(clean_name), bool(is_private), str(description or '').strip(), eff_tenant, now, now),
        )
        conn.commit()
        return dict(conn.execute(f'SELECT {_RIR_COLS} FROM ipam_rirs WHERE id = ?', (rir_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_rir(rir_id: str, *, tenant_id: str = _DEFAULT_TENANT) -> bool:
    def _guard(conn, rid: str) -> None:
        if conn.execute('SELECT id FROM ipam_aggregates WHERE rir_id = ? LIMIT 1', (rid,)).fetchone():
            raise ValueError('Cannot delete RIR while Aggregates reference it')
        if conn.execute('SELECT id FROM ipam_asns WHERE rir_id = ? LIMIT 1', (rid,)).fetchone():
            raise ValueError('Cannot delete RIR while ASNs reference it')
    return _delete_tenant_row('ipam_rirs', rir_id, tenant_id, before_delete=_guard)

def list_aggregates(*, tenant_id: str | None = None, rir_id: str = '') -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        clauses, params = ['1 = 1'], []
        if tenant_id:
            clauses.append('a.tenant_id = ?')
            params.append(_tenant(tenant_id))
        if clean_rir_id := str(rir_id or '').strip():
            clauses.append('a.rir_id = ?')
            params.append(clean_rir_id)
        rows = conn.execute(
            f"""SELECT a.id, a.prefix, a.ip_version, a.rir_id, r.name AS rir_name,
                       a.date_added, a.description, a.tenant_id, a.created_at, a.updated_at,
                       (SELECT COUNT(*) FROM prefixes p
                         WHERE COALESCE(p.tenant_id, 'tenant-default') = a.tenant_id
                           AND p.prefix_cidr <<= a.prefix_cidr) AS child_prefix_count
                  FROM ipam_aggregates a
                  JOIN ipam_rirs r ON r.id = a.rir_id
                 WHERE {' AND '.join(clauses)}
                 ORDER BY a.prefix_cidr""",
            tuple(params),
        ).fetchall()
        return [{**dict(r), 'child_prefix_count': int(r['child_prefix_count'] or 0)} for r in rows]
    finally:
        conn.close()

def create_aggregate( *, prefix: str, rir_id: str, date_added: str = '', description: str = '', tenant_id: str = _DEFAULT_TENANT,) -> dict[str, Any]:
    try:
        net = ipaddress.ip_network(str(prefix or '').strip(), strict=False)
    except ValueError as exc:
        raise ValueError(f'Invalid Aggregate CIDR: {prefix}') from exc
    canonical, eff_tenant, now = str(net), _tenant(tenant_id), _utc_now()
    agg_id = f"agg-{uuid.uuid4().hex[:12]}"
    conn = get_db_connection()
    try:
        rir = conn.execute( 'SELECT id, name FROM ipam_rirs WHERE id = ? AND tenant_id = ?',  (str(rir_id or '').strip(), eff_tenant),).fetchone()
        if not rir:
            raise ValueError('RIR not found in this security tenant')
        overlap = conn.execute(
            'SELECT prefix FROM ipam_aggregates WHERE tenant_id = ? AND ip_version = ? AND prefix_cidr && CAST(? AS cidr) LIMIT 1',
            (eff_tenant, net.version, canonical),
        ).fetchone()
        if overlap:
            raise ValueError(f'Aggregate {canonical} overlaps existing Aggregate {overlap["prefix"]}')
        conn.execute(
            """INSERT INTO ipam_aggregates
               (id, prefix, prefix_cidr, ip_version, rir_id, date_added, description, tenant_id, created_at, updated_at)
               VALUES (?, ?, CAST(? AS cidr), ?, ?, ?, ?, ?, ?, ?)""",
            (agg_id, canonical, canonical, net.version, rir['id'],  str(date_added or '').strip(), str(description or '').strip(), eff_tenant, now, now),
        )
        conn.commit()
        return dict(conn.execute(f'{_AGG_SELECT} WHERE a.id = ?', (agg_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_aggregate(aggregate_id: str, *, tenant_id: str = _DEFAULT_TENANT) -> bool:
    return _delete_tenant_row('ipam_aggregates', aggregate_id, tenant_id)

def list_asns(*, tenant_id: str | None = None, rir_id: str = '') -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        clauses, params = ['1 = 1'], []
        if tenant_id:
            clauses.append('n.tenant_id = ?')
            params.append(_tenant(tenant_id))
        if clean_rir_id := str(rir_id or '').strip():
            clauses.append('n.rir_id = ?')
            params.append(clean_rir_id)
        rows = conn.execute(f"{_ASN_SELECT} WHERE {' AND '.join(clauses)} ORDER BY n.asn", tuple(params)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def create_asn( *, asn: int, rir_id: str, site_id: str | None = None, description: str = '', tenant_id: str = _DEFAULT_TENANT,) -> dict[str, Any]:
    asn_num = int(asn)
    if not (1 <= asn_num <= 4294967295):
        raise ValueError('ASN must be between 1 and 4294967295')
    eff_tenant, now, asn_id = _tenant(tenant_id), _utc_now(), f"asn-{uuid.uuid4().hex[:12]}"
    conn = get_db_connection()
    try:
        rir = conn.execute( 'SELECT id FROM ipam_rirs WHERE id = ? AND tenant_id = ?',  (str(rir_id or '').strip(), eff_tenant),).fetchone()
        if not rir:
            raise ValueError('RIR not found in this security tenant')
        clean_site = str(site_id or '').strip() or None
        if clean_site:
            _check_site_in_tenant(conn, clean_site, eff_tenant, 'Site not found in this security tenant')
        if conn.execute('SELECT id FROM ipam_asns WHERE tenant_id = ? AND asn = ?', (eff_tenant, asn_num)).fetchone():
            raise ValueError(f'ASN {asn_num} already exists')
        conn.execute(
            """INSERT INTO ipam_asns (id, asn, rir_id, site_id, description, tenant_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (asn_id, asn_num, rir['id'], clean_site, str(description or '').strip(), eff_tenant, now, now),
        )
        conn.commit()
        return dict(conn.execute(f'{_ASN_SELECT} WHERE n.id = ?', (asn_id,)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_asn(asn_id: str, *, tenant_id: str = _DEFAULT_TENANT) -> bool:
    return _delete_tenant_row('ipam_asns', asn_id, tenant_id)
