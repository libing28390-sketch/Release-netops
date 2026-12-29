"""Read-only endpoint, IP inventory, route, neighbor and MAC path queries."""
from collections import Counter
from core.interface_utils import normalize_interface_name
from database import get_db_connection
try:
    from psycopg2.extras import DictRow as _PsycopgDictRow
except ImportError:
    _PsycopgDictRow = None
from typing import Any, Iterable, Iterator
import asyncio
import time
from services.ip_locator_parsers import ( _beijing_now_iso,  _format_mac,)

def _dict_rows(rows: Iterable[Any]) -> Iterator[dict[str, Any]]:
    # DictCursor rows from one result share a column index. Use positional
    # conversion only for a verified, complete index in cursor order.
    index = rows[0]._index if type(rows) is list and rows and type(rows[0]) is _PsycopgDictRow else None
    columns = ( tuple(index)  if index and all(type(position) is int and position == i for i, position in enumerate(index.values()))  else ())
    for row in rows:
        yield ( dict(zip(columns, row))  if columns and type(row) is _PsycopgDictRow and row._index is index and len(row) == len(columns)  else dict(row))

def _device_scope_sql(
    dev_col: str,
    authorized_device_ids: Iterable[str] | None,
    tenant_id: str | None,
    *,
    tenant_col: str = "d.tenant_id",
) -> tuple[bool, list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if tenant_id:
        clauses.append(f"COALESCE(NULLIF(BTRIM({tenant_col}), ''), 'tenant-default') = ?")
        params.append(str(tenant_id).strip())
    if authorized_device_ids is not None:
        allowed = sorted({str(d).strip() for d in authorized_device_ids if str(d).strip()})
        if not allowed:
            return False, [], []
        marks = ",".join("?" for _ in allowed)
        clauses.append(f"{dev_col} IN ({marks})")
        params.extend(allowed)
    return True, clauses, params

def _empty_scoped_result(table_name: str, columns: list[str], **extra: Any) -> dict[str, Any]:
    return {"total": 0, "entries": [], "table_name": table_name, "columns": columns, "timestamp": _beijing_now_iso(), **extra}

def get_network_endpoints(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 network_endpoints 表所有活跃终端，供前端展示。"""
    cols = ['ip', 'mac', 'hostname', 'vendor', 'os_type', 'asset_type', 'switch_id', 'switch_port', 'vlan', 'vrf', 'site', 'source_type', 'confidence', 'first_seen', 'last_seen']
    ok, scope_clauses, scope_params = _device_scope_sql("ne.switch_id", authorized_device_ids, tenant_id)
    if not ok:
        return _empty_scoped_result('network_endpoints', cols, type_stats={}, site_stats={})
    where_sql = " AND ".join(["ne.is_active = 1", *scope_clauses])
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT ne.id, ne.ip, ne.mac, ne.hostname, ne.vendor, ne.os_type, ne.asset_type, "
                "ne.switch_id, ne.switch_port, ne.vlan, ne.vrf, ne.site, ne.source_type, "
                "ne.confidence, ne.first_seen, ne.last_seen, ne.is_active, "
                "d.hostname AS device_name, d.site_id AS device_site_id, "
                "COALESCE(s.site_name, s.site_code, s_ep.site_name, s_ep.site_code, "
                "NULLIF(d.site, ''), NULLIF(ne.site, ''), '未分配站点') AS site_name "
                "FROM network_endpoints ne "
                "LEFT JOIN devices d ON d.id = ne.switch_id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                "LEFT JOIN sites s_ep ON s_ep.id = ne.site OR s_ep.site_code = ne.site OR s_ep.site_name = ne.site "
                f"WHERE {where_sql} ORDER BY ne.last_seen DESC",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        raise RuntimeError('Network endpoint inventory query failed') from exc
    entries = []
    stats = {}
    for e in _dict_rows(rows):
        if 'switch_port' in e:
            e['port'] = e['switch_port']
        e['switch_name'] = e.get('device_name') or e.get('switch_id') or ''
        # ``site`` is a legacy cache field and may contain an internal site ID.
        # Return the human-readable CMDB site name at the API boundary.
        e['site_id'] = e.get('device_site_id') or ''
        e['site'] = e.get('site_name') or e.get('site') or '未分配站点'
        if 'mac' in e:
            e['mac_display'] = _format_mac(e['mac']) if e['mac'] else '—'
        t = e.get('asset_type', 'host')
        stats[t] = stats.get(t, 0) + 1
        entries.append(e)
    site_stats = {}
    for entry in entries:
        site = entry.get('site') or '未分配站点'
        site_stats[site] = site_stats.get(site, 0) + 1
    return {
        'total': len(entries),
        'type_stats': stats,
        'site_stats': site_stats,
        'entries': entries,
        'table_name': 'network_endpoints',
        'columns': cols,
        'timestamp': _beijing_now_iso(),
    }

async def get_network_endpoints_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_network_endpoints, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

def get_ip_inventory(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 ip_inventory 表所有 IP 资产，供前端展示。"""
    cols = ['ip', 'mask', 'device_id', 'device_name', 'interface', 'type', 'last_seen']
    ok, scope_clauses, scope_params = _device_scope_sql("inv.device_id", authorized_device_ids, tenant_id)
    if not ok:
        return _empty_scoped_result('ip_inventory', cols, type_stats={}, site_stats={})
    where_sql = f" WHERE {' AND '.join(scope_clauses)}" if scope_clauses else ""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT inv.ip, inv.mask, inv.device_id, inv.interface, inv.type, inv.last_seen, "
                "d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM ip_inventory inv LEFT JOIN devices d ON inv.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))"
                f"{where_sql} ORDER BY inv.last_seen DESC",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = list(_dict_rows(rows))
    type_stats = {}
    site_stats = {}
    for e in entries:
        t = e.get('type', 'unknown')
        type_stats[t] = type_stats.get(t, 0) + 1
        site = e.get('site_name') or '未分配站点'
        site_stats[site] = site_stats.get(site, 0) + 1
    return {
        'total': len(entries),
        'type_stats': type_stats,
        'site_stats': site_stats,
        'entries': entries,
        'table_name': 'ip_inventory',
        'columns': cols,
        'timestamp': _beijing_now_iso(),
    }

async def get_ip_inventory_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_ip_inventory, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

def _routing_table_result( entries: list[dict], table_name: str, columns: list[str], *, include_protocol: bool = True,) -> dict[str, Any]:
    result: dict[str, Any] = {'total': len(entries)}
    if include_protocol:
        result['protocol_stats'] = dict(Counter(e.get('protocol', 'unknown') for e in entries))
    result['device_stats'] = dict(Counter(e.get('device_name') or e.get('device_id', 'unknown') for e in entries))
    result['site_stats'] = dict(Counter(e.get('site_name') or '未分配站点' for e in entries))
    result.update(entries=entries, table_name=table_name, columns=columns, timestamp=_beijing_now_iso())
    return result

def get_route_cache(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 route_table 表所有路由条目，供前端展示。"""
    cols = ['id', 'device_id', 'device_name', 'vrf_name', 'prefix', 'mask', 'next_hop', 'protocol', 'interface', 'metric', 'last_update']
    ok, scope_clauses, scope_params = _device_scope_sql("rc.device_id", authorized_device_ids, tenant_id)
    if not ok:
        return _routing_table_result([], 'route_table', cols)
    where_sql = f" WHERE {' AND '.join(scope_clauses)}" if scope_clauses else ""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT rc.id, rc.device_id, rc.vrf_name, rc.destination, rc.next_hop, rc.protocol, "
                "rc.outgoing_interface, rc.metric, rc.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM route_table rc LEFT JOIN devices d ON rc.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))"
                f"{where_sql} ORDER BY rc.device_id, rc.destination",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = []
    for row_dict in _dict_rows(rows):
        dest = row_dict.get('destination') or ''
        prefix, mask = dest, ''
        if '/' in dest:
            try:
                prefix, mask_len_str = dest.split('/')
                mask_len = int(mask_len_str)
                mask_int = (0xffffffff >> (32 - mask_len)) << (32 - mask_len)
                mask = f"{(mask_int >> 24) & 0xff}.{(mask_int >> 16) & 0xff}.{(mask_int >> 8) & 0xff}.{mask_int & 0xff}"
            except Exception:
                pass
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'vrf_name': row_dict.get('vrf_name') or 'default',
            'prefix': prefix,
            'mask': mask,
            'next_hop': row_dict.get('next_hop'),
            'protocol': row_dict.get('protocol'),
            'interface': row_dict.get('outgoing_interface'),
            'metric': row_dict.get('metric'),
            'last_update': row_dict.get('last_updated')
        })
    return _routing_table_result(entries, 'route_table', cols)

async def get_route_cache_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_route_cache, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

def get_routing_neighbors(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 routing_neighbors 表所有路由协议邻居条目，供前端展示。"""
    cols = ['id', 'device_id', 'device_name', 'protocol', 'neighbor_id', 'neighbor_ip', 'local_interface', 'state', 'uptime', 'remote_as', 'area_id', 'last_update']
    ok, scope_clauses, scope_params = _device_scope_sql("rn.device_id", authorized_device_ids, tenant_id)
    if not ok:
        return _routing_table_result([], 'routing_neighbors', cols)
    where_sql = " AND ".join(["LOWER(COALESCE(rn.protocol, '')) != 'bfd'", *scope_clauses])
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT rn.id, rn.device_id, rn.protocol, COALESCE(NULLIF(rn.vrf_name, ''), 'default') AS vrf_name, "
                "rn.neighbor_id, rn.neighbor_ip, "
                "rn.local_interface, rn.state, rn.uptime, rn.local_as, rn.remote_as, rn.area_id, "
                "rn.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM routing_neighbors rn LEFT JOIN devices d ON rn.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                f"WHERE {where_sql} "
                'ORDER BY rn.device_id, rn.protocol, rn.vrf_name, rn.neighbor_ip',
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = []
    for row_dict in _dict_rows(rows):
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'protocol': row_dict.get('protocol'),
            'vrf_name': row_dict.get('vrf_name') or 'default',
            'neighbor_id': row_dict.get('neighbor_id'),
            'neighbor_ip': row_dict.get('neighbor_ip'),
            'local_interface': row_dict.get('local_interface'),
            'state': row_dict.get('state'),
            'uptime': row_dict.get('uptime'),
            'local_as': row_dict.get('local_as'),
            'remote_as': row_dict.get('remote_as'),
            'area_id': row_dict.get('area_id'),
            'last_update': row_dict.get('last_updated')
        })
    return _routing_table_result(entries, 'routing_neighbors', cols)

def get_bgp_routes(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 bgp_route_table 表所有路由条目，供前端展示。"""
    cols = ['id', 'device_id', 'device_name', 'vrf_name', 'prefix', 'next_hop', 'metric', 'loc_pref', 'weight', 'as_path', 'local_as', 'is_best', 'is_active', 'last_update']
    ok, scope_clauses, scope_params = _device_scope_sql("br.device_id", authorized_device_ids, tenant_id)
    if not ok:
        return _routing_table_result([], 'bgp_route_table', cols, include_protocol=False)
    where_sql = f" WHERE {' AND '.join(scope_clauses)}" if scope_clauses else ""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT br.id, br.device_id, br.vrf_name, br.prefix, br.next_hop, br.metric, "
                "br.loc_pref, br.weight, br.as_path, br.local_as, br.is_best, br.is_active, "
                "br.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM bgp_route_table br LEFT JOIN devices d ON br.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))"
                f"{where_sql} ORDER BY br.device_id, br.vrf_name, br.prefix, br.next_hop",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = []
    for row_dict in _dict_rows(rows):
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'vrf_name': row_dict.get('vrf_name'),
            'prefix': row_dict.get('prefix'),
            'next_hop': row_dict.get('next_hop'),
            'metric': row_dict.get('metric'),
            'loc_pref': row_dict.get('loc_pref'),
            'weight': row_dict.get('weight'),
            'as_path': row_dict.get('as_path'),
            'local_as': row_dict.get('local_as'),
            'is_best': row_dict.get('is_best'),
            'is_active': row_dict.get('is_active'),
            'last_update': row_dict.get('last_updated')
        })
    return _routing_table_result(entries, 'bgp_route_table', cols, include_protocol=False)

def get_bfd_sessions(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 routing_neighbors 表中 protocol='bfd' 的 BFD 会话状态，供网络事实库展示。"""
    cols = ['id', 'device_id', 'device_name', 'site_name', 'session_id', 'peer_ip', 'local_interface', 'state', 'last_update']
    ok, scope_clauses, scope_params = _device_scope_sql("rn.device_id", authorized_device_ids, tenant_id)
    if not ok:
        empty = _routing_table_result([], 'bfd_sessions', cols, include_protocol=False)
        empty['up_count'] = 0
        empty['down_count'] = 0
        return empty
    where_sql = " AND ".join(["LOWER(COALESCE(rn.protocol, '')) = 'bfd'", *scope_clauses])
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT rn.id, rn.device_id, rn.neighbor_id AS session_name, rn.neighbor_ip AS peer_ip, "
                "rn.local_ip, rn.local_interface, COALESCE(NULLIF(rn.vrf_name, ''), 'default') AS vrf_name, "
                "rn.state, rn.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM routing_neighbors rn LEFT JOIN devices d ON rn.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                f"WHERE {where_sql} "
                "ORDER BY CASE WHEN LOWER(rn.state) = 'up' THEN 1 ELSE 0 END, d.hostname, rn.neighbor_ip",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = []
    up_count = 0
    down_count = 0
    for row_dict in _dict_rows(rows):
        st = str(row_dict.get('state') or 'unknown').strip()
        if st.lower() == 'up':
            up_count += 1
        else:
            down_count += 1
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'session_name': row_dict.get('session_name') or '-',
            'peer_ip': row_dict.get('peer_ip') or '-',
            'local_ip': row_dict.get('local_ip') or '-',
            'local_interface': row_dict.get('local_interface') or '-',
            'vrf_name': row_dict.get('vrf_name') or 'default',
            'state': st,
            'last_update': row_dict.get('last_updated'),
        })
    result = _routing_table_result(entries, 'bfd_sessions', cols, include_protocol=False)
    result['up_count'] = up_count
    result['down_count'] = down_count
    return result

async def get_routing_neighbors_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_routing_neighbors, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

async def get_bfd_sessions_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_bfd_sessions, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

async def get_bgp_routes_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_bgp_routes, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

def get_bgp_route_stats(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    """查询 bgp_route_stats 表各设备/地址族/VRF 的 BGP 路由统计及昨日对比。"""
    from services.bgp_route_stats_service import _ensure_bgp_route_stats_table
    cols = ['id', 'device_id', 'device_name', 'site_name', 'address_family', 'vrf_name', 'route_count', 'prev_day_count', 'delta_count', 'last_update']
    ok, scope_clauses, scope_params = _device_scope_sql("bs.device_id", authorized_device_ids, tenant_id)
    if not ok:
        empty = _routing_table_result([], 'bgp_route_stats', cols, include_protocol=False)
        empty.update(global_total=0, vpnv4_total=0, total_routes=0, changed_count=0)
        return empty
    where_sql = " AND ".join(["LOWER(COALESCE(bs.address_family, 'vpnv4')) = 'vpnv4'", *scope_clauses])
    try:
        conn = get_db_connection()
        try:
            _ensure_bgp_route_stats_table(conn)
            rows = conn.execute(
                "SELECT bs.id, bs.device_id, bs.address_family, bs.vrf_name, bs.route_count, "
                "bs.prev_day_count, bs.delta_count, "
                "bs.snapshot_date, bs.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM bgp_route_stats bs LEFT JOIN devices d ON bs.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                f"WHERE {where_sql} "
                "ORDER BY bs.route_count DESC, d.hostname, bs.vrf_name",
                tuple(scope_params),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    entries = []
    global_total = 0
    vpnv4_total = 0
    changed_count = 0
    for row_dict in _dict_rows(rows):
        af = str(row_dict.get('address_family') or 'ipv4').lower()
        cnt = int(row_dict.get('route_count') or 0)
        prev = row_dict.get('prev_day_count')
        delta = row_dict.get('delta_count')
        if af == 'vpnv4':
            vpnv4_total += cnt
        else:
            global_total += cnt
        if delta is not None and int(delta) != 0:
            changed_count += 1
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'address_family': af,
            'vrf_name': row_dict.get('vrf_name') or 'default',
            'route_count': cnt,
            'prev_day_count': int(prev) if prev is not None else None,
            'delta_count': int(delta) if delta is not None else None,
            'snapshot_date': row_dict.get('snapshot_date') or '',
            'last_update': row_dict.get('last_updated'),
        })
    result = _routing_table_result(entries, 'bgp_route_stats', cols, include_protocol=False)
    result['global_total'] = global_total
    result['vpnv4_total'] = vpnv4_total
    result['total_routes'] = global_total + vpnv4_total
    result['changed_count'] = changed_count
    return result

async def get_bgp_route_stats_async(*, authorized_device_ids: Iterable[str] | None = None, tenant_id: str | None = None) -> dict[str, Any]:
    return await asyncio.to_thread(get_bgp_route_stats, authorized_device_ids=authorized_device_ids, tenant_id=tenant_id)

def _canonical_mac_for_locate(raw_mac: str) -> str:
    """Normalize colon, hyphen, dotted, or bare hex MAC strings to aa:bb:cc:dd:ee:ff."""
    hex_digits = ''.join(ch for ch in str(raw_mac or '').strip().lower() if ch in '0123456789abcdef')
    if len(hex_digits) != 12:
        raise ValueError(f'Invalid MAC address format: {raw_mac}')
    return ':'.join(hex_digits[i:i + 2] for i in range(0, 12, 2))

def locate_mac_path( mac: str,  *,  site_id: str = '',  authorized_device_ids: list[str] | None = None,) -> dict[str, Any]:
    """Locate a MAC address across current FDB snapshots, topology uplinks, and reverse ARP/ND."""
    t0 = time.time()
    normalized_mac = _canonical_mac_for_locate(mac)
    allowed_ids = {str(dev_id).strip() for dev_id in (authorized_device_ids or []) if str(dev_id).strip()}
    enforce_device_filter = authorized_device_ids is not None
    requested_site = str(site_id or '').strip()
    if enforce_device_filter and not allowed_ids:
        return {
            'query_type': 'mac',
            'target_ip': normalized_mac.upper(),
            'found': False,
            'ip': '',
            'related_ips': [],
            'mac': normalized_mac,
            'mac_display': normalized_mac.upper(),
            'arp_source': None,
            'locations': [],
            'searched_devices': {'arp': [], 'mac': [], 'lldp': []},
            'trace_steps': [],
            'elapsed_ms': int((time.time() - t0) * 1000),
            'message': f'在当前授权范围的 MAC 表与 ARP/ND 快照中未找到 {normalized_mac.upper()}',
        }
    from services.ipam_current_fdb_observation_service import list_current_fdb_observations
    from services.ipam_current_endpoint_observation_service import list_current_endpoint_observations
    conn = get_db_connection()
    try:
        fdb_rows: list[dict[str, Any]] = []
        try:
            try:
                raw_fdb_rows = list_current_fdb_observations(conn, target_mac=normalized_mac)
            except TypeError as exc:
                if 'target_mac' not in str(exc):
                    raise
                raw_fdb_rows = list_current_fdb_observations(conn)
            for row in raw_fdb_rows:
                dev_id = str(row.get('source_device_id') or '').strip()
                if enforce_device_filter and dev_id not in allowed_ids:
                    continue
                if requested_site and str(row.get('site_id') or '').strip() != requested_site:
                    continue
                try:
                    row_mac = _canonical_mac_for_locate(str(row.get('mac_address') or ''))
                except ValueError:
                    continue
                if row_mac == normalized_mac:
                    fdb_rows.append(row)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        arp_rows: list[dict[str, Any]] = []
        for source in ('arp', 'ndp'):
            try:
                try:
                    raw_ep_rows = list_current_endpoint_observations(conn, observation_source=source, target_mac=normalized_mac)
                except TypeError as exc:
                    if 'target_mac' not in str(exc):
                        raise
                    raw_ep_rows = list_current_endpoint_observations(conn, observation_source=source)
                for row in raw_ep_rows:
                    dev_id = str(row.get('source_device_id') or '').strip()
                    if enforce_device_filter and dev_id not in allowed_ids:
                        continue
                    if requested_site and str(row.get('site_id') or '').strip() != requested_site:
                        continue
                    try:
                        row_mac = _canonical_mac_for_locate(str(row.get('mac_address') or ''))
                    except ValueError:
                        continue
                    if row_mac == normalized_mac:
                        arp_rows.append({**row, '_observation_source': source})
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
        # Load topology links for uplink/next-hop detection only when FDB hits exist
        uplink_by_dev_port: dict[tuple[str, str], list[dict[str, str]]] = {}
        if fdb_rows:
            try:
                fdb_dev_ids = sorted({str(r.get('source_device_id') or '').strip() for r in fdb_rows if str(r.get('source_device_id') or '').strip()})
                if fdb_dev_ids:
                    fdb_marks = ','.join('?' for _ in fdb_dev_ids)
                    link_rows = conn.execute(
                        f"""SELECT tl.source_device_id, tl.source_port, tl.target_device_id, tl.target_port,
                                   ds.hostname AS source_hostname, dt.hostname AS target_hostname
                              FROM topology_links tl
                              LEFT JOIN devices ds ON ds.id = tl.source_device_id
                              LEFT JOIN devices dt ON dt.id = tl.target_device_id
                             WHERE (tl.source_device_id IN ({fdb_marks}) OR tl.target_device_id IN ({fdb_marks}))
                               AND COALESCE(tl.status, 'up') NOT IN ('down', 'stale', 'inactive', 'deleted')""",
                        tuple([*fdb_dev_ids, *fdb_dev_ids]),
                    ).fetchall()
                else:
                    link_rows = []
                for link in link_rows:
                    src_dev = str(link['source_device_id'] or '').strip()
                    tgt_dev = str(link['target_device_id'] or '').strip()
                    src_port = normalize_interface_name(str(link['source_port'] or ''))
                    tgt_port = normalize_interface_name(str(link['target_port'] or ''))
                    if src_dev and src_port and tgt_dev:
                        uplink_by_dev_port.setdefault((src_dev, src_port), []).append({
                            'neighbor_device_id': tgt_dev,
                            'neighbor_device_name': str(link['target_hostname'] or tgt_dev),
                            'neighbor_port': str(link['target_port'] or ''),
                        })
                    if tgt_dev and tgt_port and src_dev:
                        uplink_by_dev_port.setdefault((tgt_dev, tgt_port), []).append({
                            'neighbor_device_id': src_dev,
                            'neighbor_device_name': str(link['source_hostname'] or src_dev),
                            'neighbor_port': str(link['source_port'] or ''),
                        })
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
        device_ip_map: dict[str, str] = {}
        hit_device_ids = sorted({  str(r.get('source_device_id') or '').strip()  for r in [*fdb_rows, *arp_rows]  if r.get('source_device_id') })
        if hit_device_ids:
            marks = ','.join('?' for _ in hit_device_ids)
            for dev in conn.execute( f'SELECT id, ip_address FROM devices WHERE id IN ({marks})',  tuple(hit_device_ids),).fetchall():
                device_ip_map[str(dev['id'])] = str(dev['ip_address'] or '')
    finally:
        conn.close()
    fdb_device_vlans = { (str(r.get('source_device_id') or '').strip(), str(r.get('vlan_id') or ''))  for r in fdb_rows}
    locations: list[dict[str, Any]] = []
    trace_steps: list[dict[str, Any]] = []
    for row in fdb_rows:
        dev_id = str(row.get('source_device_id') or '').strip()
        dev_name = str(row.get('source_device_name') or dev_id)
        port_name = str(row.get('interface_name') or '')
        norm_port = str(row.get('normalized_interface_name') or normalize_interface_name(port_name))
        vlan_str = str(row.get('vlan_id') or '')
        neighbors = uplink_by_dev_port.get((dev_id, norm_port), [])
        is_uplink = len(neighbors) > 0
        stop_reason = ''
        if is_uplink:
            downstream_observed = any( (n['neighbor_device_id'], vlan_str) in fdb_device_vlans  for n in neighbors)
            if len(neighbors) > 1:
                stop_reason = 'multiple_uplink_neighbors'
            elif not downstream_observed:
                stop_reason = 'missing_downstream_fdb_snapshot'
            else:
                stop_reason = 'traced_to_downstream_switch'
        observed_at = str(row.get('observed_at') or '')
        location = {
            'switch_id': dev_id,
            'switch_name': dev_name,
            'switch_ip': device_ip_map.get(dev_id, ''),
            'site_id': str(row.get('site_id') or ''),
            'site_name': str(row.get('site_name') or ''),
            'port': port_name,
            'vlan': vlan_str,
            'mac_type': str(row.get('entry_type') or 'dynamic'),
            'is_uplink': is_uplink,
            'uplink_neighbors': neighbors,
            'stop_reason': stop_reason,
            'observed_at': observed_at,
            'address_space_id': str(row.get('address_space_id') or ''),
            'address_space_name': str(row.get('address_space_name') or ''),
        }
        locations.append(location)
        trace_steps.append({
            'step': 'fdb_lookup',
            'device_id': dev_id,
            'device_name': dev_name,
            'port': port_name,
            'vlan': vlan_str,
            'is_uplink': is_uplink,
            'neighbors': neighbors,
            'stop_reason': stop_reason or 'access_port_candidate',
            'observed_at': observed_at,
        })
    # Place confirmed access ports before uplink hops, then newest observation first.
    locations.sort(key=lambda item: (1 if item['is_uplink'] else 0, item['switch_name'], item['port']))
    related_ips: list[dict[str, Any]] = []
    seen_ip_keys: set[tuple[str, str, str]] = set()
    for row in arp_rows:
        ip_val = str(row.get('ip_address') or '').strip()
        if not ip_val:
            continue
        space_id = str(row.get('address_space_id') or '')
        vlan_val = str(row.get('vlan_id') or '')
        key = (ip_val, space_id, vlan_val)
        if key in seen_ip_keys:
            continue
        seen_ip_keys.add(key)
        related_ips.append({
            'ip': ip_val,
            'source': str(row.get('_observation_source') or 'arp'),
            'device_id': str(row.get('source_device_id') or ''),
            'device_name': str(row.get('source_device_name') or ''),
            'interface_name': str(row.get('interface_name') or ''),
            'vlan': vlan_val,
            'site_id': str(row.get('site_id') or ''),
            'site_name': str(row.get('site_name') or ''),
            'address_space_id': space_id,
            'address_space_name': str(row.get('address_space_name') or ''),
            'observed_at': str(row.get('observed_at') or ''),
        })
    primary_arp = related_ips[0] if related_ips else None
    found = len(locations) > 0 or len(related_ips) > 0
    return {
        'query_type': 'mac',
        'target_ip': primary_arp['ip'] if primary_arp else normalized_mac.upper(),
        'found': found,
        'ip': primary_arp['ip'] if primary_arp else '',
        'related_ips': related_ips,
        'mac': normalized_mac,
        'mac_display': normalized_mac.upper(),
        'arp_source': {
            'device_id': primary_arp['device_id'],
            'device': primary_arp['device_name'],
            'device_ip': device_ip_map.get(primary_arp['device_id'], ''),
            'interface': primary_arp['interface_name'],
            'vlan': primary_arp['vlan'],
            'source': primary_arp['source'],
            'observed_at': primary_arp['observed_at'],
        } if primary_arp else None,
        'locations': locations,
        'searched_devices': {
            'arp': sorted({item['device_name'] for item in related_ips if item.get('device_name')}),
            'mac': sorted({item['switch_name'] for item in locations if item.get('switch_name')}),
            'lldp': [],
        },
        'trace_steps': trace_steps,
        'elapsed_ms': int((time.time() - t0) * 1000),
        'message': ( '' if found else f'在当前授权范围的 MAC 表与 ARP/ND 快照中未找到 {normalized_mac.upper()}'),
    }

async def locate_mac_path_async( mac: str,  *,  site_id: str = '',  authorized_device_ids: list[str] | None = None,) -> dict[str, Any]:
    return await asyncio.to_thread( locate_mac_path,  mac,  site_id=site_id,  authorized_device_ids=authorized_device_ids,)
