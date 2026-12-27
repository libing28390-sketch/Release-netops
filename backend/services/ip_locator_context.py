"""Combine IPAM, interface, VLAN and topology evidence for one address."""
from core.interface_utils import normalize_interface_name
from database import get_db_connection
from services.vlan_discovery_service import is_svi_interface
from services.vlan_discovery_service import parse_vlan_id_from_interface
from services.vlan_discovery_service import parse_vlan_values
from typing import Any, Iterable
from functools import lru_cache
import ipaddress
import logging
from services.ip_locator_parsers import ( _beijing_now_iso,  _format_mac,  _normalize_mac,  _parse_vlan_id,)
from services.ip_locator_port_evidence import (
    _TRACE_AGGREGATION_NAME_RE,
    _TRACE_PHYSICAL_TYPES,
    _load_trace_port_identity,
    _trace_identity_confirms_access_terminal,
    _trace_observation_age_seconds,
)
logger = logging.getLogger(__name__)
ENDPOINT_CACHE_TTL_SECONDS = 600
# Reserve space for the 1,000 routes fetched below. Admitting every prefix of
# a large table would evict the previous scan before any CIDR could be reused.
_PREFIX_CACHE_BUDGET = 3072

@lru_cache(maxsize=4096)
def _cached_cidr(text: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    """Share parsed CIDRs only. Never retain a route, prefix row or lookup result."""
    return ipaddress.ip_network(text, strict=False)

def _locator_network(value: Any, *, prefix_index: int = 0) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    # Keep ip_network's non-string semantics and bound retained input size.
    if prefix_index < _PREFIX_CACHE_BUDGET and type(value) is str and len(value) <= 128:
        return _cached_cidr(value)
    return ipaddress.ip_network(value, strict=False)

def _row_value(row: Any, key: str, default: Any = '') -> Any:
    """Read a mapping-like database row and a plain dict uniformly."""
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default

def _route_is_direct(row: Any) -> bool:
    protocol = str(_row_value(row, 'protocol') or '').strip().lower()
    next_hop = str(_row_value(row, 'next_hop') or '').strip().lower()
    return protocol in {'connected', 'direct', 'local', 'directly connected'} or next_hop in { 'direct', 'directly connected', 'connected', 'on-link', 'onlink',}

def _select_best_route( route_rows: list[Any],  ip_obj: ipaddress._BaseAddress | None,  *,  gateway_device_id: str = '',  access_device_id: str = '',) -> Any | None:
    """Select an evidence-backed route for an endpoint IP.

    Longest prefix remains the primary rule.  When several devices advertise
    the same prefix, a Prefix-bound gateway wins first, then a directly
    connected route, then the access device.  This prevents an arbitrary OSPF
    advertisement from hiding the SVI that owns the endpoint subnet.
    """
    if ip_obj is None:
        return None
    matches: list[tuple[Any, ipaddress._BaseNetwork]] = []
    for row in route_rows:
        try:
            network = _locator_network(str(_row_value(row, 'destination') or ''))
        except (ValueError, TypeError):
            continue
        if network.version == ip_obj.version and ip_obj in network:
            matches.append((row, network))
    if not matches:
        return None
    longest_prefix = max(network.prefixlen for _, network in matches)
    candidates = [(row, network) for row, network in matches if network.prefixlen == longest_prefix]
    gateway_device_id = str(gateway_device_id or '')
    access_device_id = str(access_device_id or '')
    def score(item: tuple[Any, ipaddress._BaseNetwork]) -> tuple[int, int, int, str]:
        row = item[0]
        device_id = str(_row_value(row, 'device_id') or '')
        return (
            int(bool(gateway_device_id and device_id == gateway_device_id)),
            int(_route_is_direct(row)),
            int(bool(access_device_id and device_id == access_device_id)),
            str(_row_value(row, 'last_updated') or ''),
        )
    return max(candidates, key=score)[0]

def _interface_status_is_unknown(value: Any) -> bool:
    return str(value or '').strip().lower() in {'', 'unknown', '-', '--'}

def _ctx_savepoint_fetchall(conn, sql: str, params: tuple[Any, ...] = (), *, sp_name: str = '_nexora_ctx_sp') -> list[Any]:
    sp_created = False
    try:
        try:
            conn.execute(f'SAVEPOINT {sp_name}')
            sp_created = True
        except Exception:
            sp_created = False
        rows = list(conn.execute(sql, params).fetchall())
        if sp_created:
            conn.execute(f'RELEASE SAVEPOINT {sp_name}')
        return rows
    except Exception:
        if sp_created:
            try:
                conn.execute(f'ROLLBACK TO SAVEPOINT {sp_name}')
                conn.execute(f'RELEASE SAVEPOINT {sp_name}')
            except Exception:
                pass
        return []

def _locator_vlan_member_candidates( conn,  *,  device_id: str,  vlan_id: Any,  target_mac: Any,) -> list[dict[str, Any]]:
    """Join a current ARP MAC to same-device VLAN member and FDB evidence.

    VLAN membership alone is only a port candidate. A port is confirmed here
    only when the current MAC table reports the target MAC on that port and
    interface/VLAN evidence confirms a physical access terminal.
    """
    device_id = str(device_id or '').strip()
    vlan_number = _parse_vlan_id(vlan_id)
    normalized_mac = _normalize_mac(str(target_mac or ''))
    if not device_id or not vlan_number:
        return []
    interface_by_name: dict[str, dict[str, Any]] = {}
    all_interface_rows: list[dict[str, Any]] = []
    vlan_obs_by_norm: dict[str, dict[str, Any]] = {}
    try:
        for raw in _ctx_savepoint_fetchall(
            conn,
            '''SELECT id, device_id, interface_name, description, interface_type,
                      parent_interface_id, channel_group, switchport_mode,
                      access_vlan, native_vlan, allowed_vlans, admin_status,
                      oper_status, last_seen
               FROM interfaces WHERE device_id = ?''',
            (device_id,),
            sp_name='_nexora_ctx_ifaces',
        ):
            row = dict(raw)
            all_interface_rows.append(row)
            interface_name = str(row.get('interface_name') or '').strip()
            key = normalize_interface_name(interface_name).lower()
            if not key or is_svi_interface(interface_name) or parse_vlan_id_from_interface(interface_name) == vlan_number:
                continue
            memberships = ( parse_vlan_values(row.get('access_vlan'))  | parse_vlan_values(row.get('native_vlan'))  | parse_vlan_values(row.get('allowed_vlans')))
            if vlan_number in memberships:
                row['source'] = 'interface_inventory'
                row['port_mode'] = str(row.get('switchport_mode') or 'unknown')
                row['tagging'] = 'unknown'
                interface_by_name[key] = row
        current_vlan_ports = _ctx_savepoint_fetchall(
            conn,
            '''SELECT p.vlan_id, p.interface_name, p.normalized_interface_name, p.port_mode,
                      p.tagging, p.observed_at,
                      p.observed_at AS vlan_observed_at,
                      i.interface_name AS observed_interface_name,
                      i.interface_type,
                      i.interface_type AS observed_interface_type,
                      i.description AS observed_description,
                      i.admin_status AS observed_admin_status,
                      i.oper_status AS observed_oper_status,
                      i.observed_at AS interface_observed_at
               FROM cmdb_device_vlan_port_observations p
               JOIN cmdb_collection_snapshots vlan_snapshot
                 ON vlan_snapshot.device_id = p.device_id
                AND vlan_snapshot.domain = 'vlan_inventory'
                AND vlan_snapshot.successful_generation = p.generation
               LEFT JOIN cmdb_device_interface_observations i
                 ON i.device_id = p.device_id
                AND LOWER(i.normalized_interface_name) = LOWER(p.normalized_interface_name)
               LEFT JOIN cmdb_collection_snapshots interface_snapshot
                 ON interface_snapshot.device_id = i.device_id
                AND interface_snapshot.domain = 'interface_inventory'
                AND interface_snapshot.successful_generation = i.generation
               WHERE p.device_id = ? AND p.vlan_id = ?
                 AND (i.device_id IS NULL OR interface_snapshot.successful_generation IS NOT NULL)
               ORDER BY p.observed_at DESC''',
            (device_id, vlan_number),
            sp_name='_nexora_ctx_vlan_obs',
        )
        for raw in current_vlan_ports:
            row = dict(raw)
            interface_name = str(row.get('interface_name') or '').strip()
            key = str(row.get('normalized_interface_name') or '').strip().lower()
            key = key or normalize_interface_name(interface_name).lower()
            if key and key not in vlan_obs_by_norm:
                vlan_obs_by_norm[key] = row
            if not key or is_svi_interface(interface_name) or parse_vlan_id_from_interface(interface_name) == vlan_number:
                continue
            existing = interface_by_name.get(key, {})
            interface_by_name[key] = {
                **existing,
                'interface_name': interface_name or existing.get('interface_name') or '',
                'description': row.get('observed_description') or existing.get('description') or '',
                'interface_type': row.get('interface_type') or existing.get('interface_type') or '',
                'admin_status': row.get('observed_admin_status') or existing.get('admin_status') or '',
                'oper_status': row.get('observed_oper_status') or existing.get('oper_status') or '',
                'port_mode': str(row.get('port_mode') or 'unknown'),
                'tagging': str(row.get('tagging') or 'unknown'),
                'last_seen': row.get('observed_at') or existing.get('last_seen') or '',
                'source': 'cmdb_cli_snapshot',
            }
        mac_matches: dict[str, list[dict[str, Any]]] = {}
        if normalized_mac:
            for raw in _ctx_savepoint_fetchall(
                conn,
                '''SELECT mac_address, interface_name, last_updated
                   FROM mac_table WHERE device_id = ? AND vlan_id = ?''',
                (device_id, vlan_number),
                sp_name='_nexora_ctx_mac_vlan',
            ):
                row = dict(raw)
                if _normalize_mac(str(row.get('mac_address') or '')) != normalized_mac:
                    continue
                interface_name = str(row.get('interface_name') or '').strip()
                key = normalize_interface_name(interface_name).lower()
                if not key:
                    continue
                mac_matches.setdefault(key, []).append(row)
                interface_by_name.setdefault(key, {
                    'interface_name': interface_name,
                    'description': '',
                    'interface_type': '',
                    'port_mode': 'unknown',
                    'tagging': 'unknown',
                    'last_seen': '',
                    'source': 'mac_table',
                })
    except Exception as exc:
        logger.debug('[IPLocator] VLAN member evidence unavailable for %s/%s: %s', device_id, vlan_number, exc)
        return []
    candidates: list[dict[str, Any]] = []
    for key, row in interface_by_name.items():
        interface_name = str(row.get('interface_name') or '').strip()
        matching_mac_rows = mac_matches.get(key, [])
        latest_mac_row = max( matching_mac_rows,  key=lambda item: str(item.get('last_updated') or ''),  default=None,)
        mac_age = _trace_observation_age_seconds(latest_mac_row.get('last_updated')) if latest_mac_row else None
        mac_is_fresh = bool( latest_mac_row  and mac_age is not None  and -60 <= mac_age <= ENDPOINT_CACHE_TTL_SECONDS)
        identity = _load_trace_port_identity(
            conn,
            device_id,
            interface_name,
            vlan_number,
            preloaded_interfaces=all_interface_rows,
            preloaded_vlan_port_obs=vlan_obs_by_norm,
        )
        access_confirmed = bool( mac_is_fresh  and _trace_identity_confirms_access_terminal(identity))
        candidates.append({
            'device_id': device_id,
            'interface_name': interface_name,
            'description': str(row.get('description') or '').strip(),
            'interface_type': str(row.get('interface_type') or '').strip(),
            'port_mode': str(row.get('port_mode') or 'unknown'),
            'tagging': str(row.get('tagging') or 'unknown'),
            'admin_status': str(row.get('admin_status') or ''),
            'oper_status': str(row.get('oper_status') or ''),
            'source': str(row.get('source') or 'interface_inventory'),
            'last_seen': row.get('last_seen') or '',
            'mac_match': bool(latest_mac_row),
            'mac_match_last_updated': latest_mac_row.get('last_updated') if latest_mac_row else '',
            'mac_match_fresh': mac_is_fresh,
            'access_confirmed': access_confirmed,
            'evidence': list(identity.get('access_evidence') or []),
        })
    candidates.sort( key=lambda item: (  not item['access_confirmed'],  not item['mac_match'],  normalize_interface_name(item['interface_name']).lower(), ))
    return candidates

def _load_locator_topology_links(
    conn,
    device_id: str = '',
    *,
    tenant_id: str | None = None,
    authorized_device_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Current managed LLDP links for locator uplink/path projection.

    Reads the compatibility ``topology_links`` projection first. When it is
    empty (discovery writes the evidence graph before that projection is
    rebuilt, or the projection is not maintained), falls back to the physical
    evidence graph exactly like ``GET /api/topology/links`` does, so the
    locator and the Topology page agree on which links exist.
    """
    if authorized_device_ids is not None and not authorized_device_ids:
        return []
    where = ["COALESCE(status, 'unknown') <> 'stale'"]
    params: list[Any] = []
    if authorized_device_ids is not None:
        dev_list = sorted(authorized_device_ids)
        placeholders = ','.join('?' for _ in dev_list)
        where.append(f"(source_device_id IN ({placeholders}) AND target_device_id IN ({placeholders}))")
        params.extend(dev_list)
        params.extend(dev_list)
    rows = [
        dict(row)
        for row in conn.execute(
            f'''SELECT source_device_id, source_hostname, source_port,
                       target_device_id, target_hostname, target_port,
                       status, last_seen
                FROM topology_links
                WHERE {' AND '.join(where)}''',
            tuple(params),
        ).fetchall()
    ]
    if rows:
        return rows
    resolved_tenant = str(tenant_id or '').strip() or 'tenant-default'
    if not tenant_id and device_id:
        t_rows = _ctx_savepoint_fetchall(
            conn,
            "SELECT COALESCE(NULLIF(tenant_id, ''), 'tenant-default') AS tenant_id FROM devices WHERE id = ?",
            (device_id,),
            sp_name='_nexora_ctx_link_tenant',
        )
        if t_rows and t_rows[0]['tenant_id']:
            resolved_tenant = str(t_rows[0]['tenant_id'])
    try:
        from services.topology_graph_service import get_physical_links
        return [
            {
                'source_device_id': link.get('source_device_id') or '',
                'source_hostname': link.get('source_hostname') or '',
                'source_port': link.get('source_port') or '',
                'target_device_id': link.get('target_device_id') or '',
                'target_hostname': link.get('target_hostname') or '',
                'target_port': link.get('target_port') or '',
                'status': link.get('status') or 'active',
                'last_seen': link.get('last_seen') or '',
            }
            for link in get_physical_links(tenant_id=resolved_tenant, include_stale=False)
            if str(link.get('status') or 'active').lower() != 'stale'
            and (
                authorized_device_ids is None
                or (
                    str(link.get('source_device_id') or '') in authorized_device_ids
                    and str(link.get('target_device_id') or '') in authorized_device_ids
                )
            )
        ]
    except Exception as exc:
        logger.debug("[IPLocator] evidence-graph link fallback unavailable (%s)", type(exc).__name__)
        return []

def build_locator_context(
    target_ip: str,
    result: dict[str, Any] | None = None,
    *,
    allow_live_interface_status: bool,
    read_live_status,
    tenant_id: str | None = None,
    authorized_device_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Aggregate existing IPAM, endpoint, interface and route facts for one IP.

    V2 queued runs pass ``allow_live_interface_status=False`` so this
    supplemental projection cannot issue an unqueued device CLI request.
    Legacy synchronous callers retain the historical read-only enrichment.
    """
    context: dict[str, Any] = {
        'address': { 'ip': target_ip, 'type': 'unknown', 'prefix': '', 'prefix_length': None,  'netmask': '', 'network_type': '', 'purpose': '', 'status': '', 'last_seen': '',},
        'l2': {
            'mac': '', 'vlan': '', 'vlan_name': '', 'vlan_source': 'unknown',
            'switch_id': '', 'switch_name': '', 'port': '', 'description': '',
            'admin_status': '', 'oper_status': '', 'mode': '', 'native_vlan': '',
            'allowed_vlans': '', 'last_seen': '',
            'port_confidence': 'unknown', 'port_source': '',
            'arp_device_id': '', 'arp_device': '', 'arp_interface': '',
            'vlan_member_candidates': [],
        },
        'l3': {
            'gateway': '', 'gateway_device': '', 'gateway_device_id': '',
            'gateway_interface': '', 'vrf': '',
            'next_hop': '', 'route_source': '', 'route_interface': '', 'route_last_updated': '',
            'upstream_devices': [], 'downstream_devices': [], 'adjacent_devices': [],
        },
        'business': {
            'hostname': '', 'asset_type': '', 'department': '', 'tenant': '', 'site': '',
            'owner': '', 'criticality': '', 'description': '', 'config_backup_at': '',
            'business_systems': [], 'business_level': '',
            'open_alerts': [],
        },
        'freshness': { 'endpoint_last_seen': '', 'arp_last_updated': '', 'mac_last_updated': '',  'interface_last_seen': '', 'collected_at': _beijing_now_iso(),},
        'path': [],
    }
    def set_if_empty(target: dict[str, Any], key: str, value: Any) -> None:
        if target.get(key) in (None, '', 'unknown') and value not in (None, ''):
            target[key] = value
    try:
        ip_obj = ipaddress.ip_address(target_ip)
    except ValueError:
        ip_obj = None
    norm_tenant = str(tenant_id or '').strip() or None
    auth_dev_set: set[str] | None = (
        {str(d).strip() for d in authorized_device_ids if str(d).strip()}
        if authorized_device_ids is not None
        else None
    )
    try:
        conn = get_db_connection()
        try:
            if norm_tenant:
                ip_rows = conn.execute(
                    '''SELECT ip.subnet_id, ip.address, ip.hostname, ip.mac_address, ip.device_id,
                              ip.interface_name, ip.device_type, ip.status, ip.description,
                              ip.last_seen
                       FROM ip_addresses ip
                       JOIN prefixes p_scope ON p_scope.id = ip.subnet_id
                       WHERE (ip.address = ? OR ip.ip_address = ?)
                         AND COALESCE(NULLIF(p_scope.tenant_id, ''), 'tenant-default') = ?
                       LIMIT 2''',
                    (target_ip, target_ip, norm_tenant),
                ).fetchall()
            else:
                ip_rows = conn.execute(
                    '''SELECT ip.subnet_id, ip.address, ip.hostname, ip.mac_address, ip.device_id,
                              ip.interface_name, ip.device_type, ip.status, ip.description,
                              ip.last_seen
                       FROM ip_addresses ip
                       WHERE ip.address = ? OR ip.ip_address = ?
                       LIMIT 2''',
                    (target_ip, target_ip),
                ).fetchall()
            # A bare IP can refer to several address spaces. Do not pick an arbitrary binding.
            if len(ip_rows) > 1:
                context['address']['ledger_status'] = 'ambiguous'
                return context
            ip_row = ip_rows[0] if ip_rows else None
            context['address']['ledger_status'] = (ip_row['status'] or 'active') if ip_row else ''
            _prefix_select = '''SELECT p.id, p.prefix, p.name, p.network_type, p.gateway, p.vlan_id,
                          p.vrf_id, p.site_id, p.tenant_id, p.gateway_device_id,
                          p.gateway_interface_id, p.description,
                          vl.vlan_id AS vlan_number, vl.name AS vlan_name,
                          v.vrf_name, s.site_name, t.name AS tenant_name,
                          gd.hostname AS gateway_device_name,
                          gi.interface_name AS gateway_interface_name
                   FROM prefixes p
                   LEFT JOIN vlans vl ON p.vlan_id = vl.id
                   LEFT JOIN vrfs v ON p.vrf_id = v.id
                   LEFT JOIN sites s ON p.site_id = s.id
                   LEFT JOIN tenants t ON p.tenant_id = t.id
                   LEFT JOIN devices gd ON p.gateway_device_id = gd.id
                   LEFT JOIN interfaces gi ON p.gateway_interface_id = gi.id'''
            prefix_rows: list[Any] = []
            if ip_obj:
                if ip_row and ip_row['subnet_id']:
                    if norm_tenant:
                        prefix_rows = list(conn.execute(
                            f"{_prefix_select} WHERE p.id = ? AND COALESCE(NULLIF(p.tenant_id, ''), 'tenant-default') = ?",
                            (ip_row['subnet_id'], norm_tenant),
                        ).fetchall())
                    else:
                        prefix_rows = list(conn.execute(
                            f'{_prefix_select} WHERE p.id = ?',
                            (ip_row['subnet_id'],),
                        ).fetchall())
                else:
                    if norm_tenant:
                        prefix_rows = _ctx_savepoint_fetchall(
                            conn,
                            f"{_prefix_select} WHERE p.prefix_cidr >>= CAST(? AS inet) AND COALESCE(NULLIF(p.tenant_id, ''), 'tenant-default') = ? ORDER BY masklen(p.prefix_cidr) DESC LIMIT 4",
                            (target_ip, norm_tenant),
                            sp_name='_nexora_ctx_pfx_gist',
                        )
                    else:
                        prefix_rows = _ctx_savepoint_fetchall(
                            conn,
                            f'{_prefix_select} WHERE p.prefix_cidr >>= CAST(? AS inet) ORDER BY masklen(p.prefix_cidr) DESC LIMIT 4',
                            (target_ip,),
                            sp_name='_nexora_ctx_pfx_gist',
                        )
                    if not prefix_rows:
                        if norm_tenant:
                            prefix_rows = list(conn.execute(
                                f"{_prefix_select} WHERE COALESCE(NULLIF(p.tenant_id, ''), 'tenant-default') = ?",
                                (norm_tenant,),
                            ).fetchall())
                        else:
                            prefix_rows = list(conn.execute(_prefix_select).fetchall())
            best_prefix = None
            best_network = None
            if ip_obj:
                for index, row in enumerate(prefix_rows):
                    if ip_row and ip_row['subnet_id'] and row['id'] != ip_row['subnet_id']:
                        continue
                    try:
                        network = _locator_network(row['prefix'], prefix_index=index)
                    except (ValueError, TypeError, KeyError):
                        continue
                    if network.version == ip_obj.version and ip_obj in network and ( best_network is None or network.prefixlen > best_network.prefixlen):
                        best_prefix, best_network = row, network
            if best_prefix and best_network is not None:
                context['address'].update({
                    'type': best_prefix['network_type'] or 'server',
                    'prefix': best_prefix['prefix'] or '',
                    'prefix_length': best_network.prefixlen,
                    'netmask': str(best_network.netmask),
                    'network_type': best_prefix['network_type'] or '',
                    'purpose': best_prefix['name'] or best_prefix['description'] or '',
                })
                context['l3'].update({
                    'gateway': best_prefix['gateway'] or '',
                    'gateway_device': best_prefix['gateway_device_name'] or best_prefix['gateway_device_id'] or '',
                    'gateway_device_id': best_prefix['gateway_device_id'] or '',
                    'gateway_interface': best_prefix['gateway_interface_name'] or best_prefix['gateway_interface_id'] or '',
                    'vrf': best_prefix['vrf_name'] or best_prefix['vrf_id'] or '',
                })
                context['business'].update({
                    'tenant': best_prefix['tenant_name'] or best_prefix['tenant_id'] or '',
                    'site': best_prefix['site_name'] or best_prefix['site_id'] or '',
                })
                if best_prefix['vlan_number']:
                    context['l2'].update({  'vlan': str(best_prefix['vlan_number']),  'vlan_name': best_prefix['vlan_name'] or '',  'vlan_source': 'ipam_prefix', })
                elif best_prefix['vlan_id']:
                    prefix_vlan = _parse_vlan_id(best_prefix['vlan_id'])
                    if prefix_vlan:
                        context['l2'].update({  'vlan': str(prefix_vlan),  'vlan_source': 'ipam_prefix_id', })
            if ip_row:
                context['address']['status'] = ip_row['status'] or ''
                context['address']['last_seen'] = ip_row['last_seen'] or ''
                set_if_empty(context['address'], 'type', ip_row['device_type'])
                set_if_empty(context['business'], 'hostname', ip_row['hostname'])
                set_if_empty(context['business'], 'description', ip_row['description'])
                set_if_empty(context['l2'], 'mac', ip_row['mac_address'])
            endpoint = None
            if auth_dev_set is None or auth_dev_set:
                ep_where = ['ne.ip = ?', 'ne.is_active = 1']
                ep_params: list[Any] = [target_ip]
                if auth_dev_set is not None:
                    dev_list = sorted(auth_dev_set)
                    ep_where.append(f"ne.switch_id IN ({','.join('?' for _ in dev_list)})")
                    ep_params.extend(dev_list)
                elif norm_tenant:
                    ep_where.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?")
                    ep_params.append(norm_tenant)
                endpoint = conn.execute(
                    f'''SELECT ne.ip, ne.mac, ne.hostname, ne.asset_type, ne.switch_id,
                               ne.switch_port, ne.vlan, ne.vrf, ne.site, ne.source_type,
                               ne.last_seen, d.hostname AS switch_name, d.owner_team,
                               d.criticality, d.site_id AS device_site_id,
                               COALESCE(s.site_name, s.site_code, d.site) AS device_site
                        FROM network_endpoints ne
                        LEFT JOIN devices d ON d.id = ne.switch_id
                        LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))
                        WHERE {' AND '.join(ep_where)}
                        ORDER BY ne.last_seen DESC LIMIT 1''',
                    tuple(ep_params),
                ).fetchone()
            endpoint_needs_retrace = False
            endpoint_identity: dict[str, Any] = {}
            if endpoint:
                endpoint_port = str(endpoint['switch_port'] or '').strip()
                endpoint_normalized = normalize_interface_name(endpoint_port).lower()
                if _TRACE_AGGREGATION_NAME_RE.fullmatch(endpoint_normalized):
                    endpoint_needs_retrace = True
                elif endpoint['switch_id'] and endpoint_port:
                    endpoint_identity = _load_trace_port_identity( conn,  str(endpoint['switch_id']),  endpoint_port,  endpoint.get('vlan'),)
                    # The context view may retain a physical endpoint as a
                    # historical L2 hint when VLAN discovery has not populated
                    # the access VLAN yet.  It must still reject logical,
                    # Trunk, and known non-physical endpoints.  The locate
                    # result itself uses the stricter terminal predicate and
                    # will never fast-path an unverified endpoint cache.
                    endpoint_needs_retrace = bool(
                        endpoint_identity.get('is_aggregation')
                        or endpoint_identity.get('is_trunk')
                        or ( endpoint_identity.get('has_interface_record')  and not endpoint_identity.get('is_physical'))
                    )
            location = None
            trace_port_candidate = None
            if result:
                result_locations = result.get('locations') or []
                location = next((
                    item for item in result_locations
                    if not item.get('is_uplink')
                    and str(item.get('type') or '') in { 'PATH_TRACED', 'PATH_TRACED_PARTIAL', 'SNMP_ENDPOINT',}
                ), None)
                if location is None:
                    trace_port_candidate = next((
                        item for item in result_locations
                        if item.get('port')
                        and str(item.get('type') or '') not in {'ARP_DIRECT', 'DEVICE_INTERFACE'}
                    ), None)
            l2 = context['l2']
            if location:
                l2.update({
                    'mac': (location.get('mac') or (endpoint['mac'] if endpoint else '') or l2['mac']),
                    'vlan': location.get('vlan') or (endpoint['vlan'] if endpoint else '') or l2['vlan'],
                    'vlan_source': location.get('vlan_source') or l2['vlan_source'],
                    'switch_id': str(location.get('switch_id') or ''),
                    'switch_name': location.get('switch_name') or '',
                    'port': location.get('port') or '',
                    'port_confidence': 'confirmed',
                    'port_source': str(location.get('type') or 'locator_trace'),
                })
            elif ( endpoint  and not endpoint_needs_retrace  and not (result and result.get('trace_status') == 'incomplete')):
                endpoint_is_access = _trace_identity_confirms_access_terminal(endpoint_identity)
                l2.update({
                    'mac': endpoint['mac'] or l2['mac'],
                    'vlan': endpoint['vlan'] or l2['vlan'],
                    'vlan_source': endpoint['source_type'] or l2['vlan_source'],
                    'switch_id': endpoint['switch_id'] or '',
                    'switch_name': endpoint['switch_name'] or endpoint['switch_id'] or '',
                    'port': endpoint['switch_port'] or '',
                    'port_confidence': 'confirmed' if endpoint_is_access else 'candidate',
                    'port_source': endpoint['source_type'] or 'network_endpoints',
                })
                # ``network_endpoints`` is an active observation even when
                # the IPAM address table has no explicit allocation row.
                # Surface that fact instead of rendering a misleading ``-``.
                if _interface_status_is_unknown(context['address'].get('status')):
                    context['address']['status'] = 'active'
                context['freshness']['endpoint_last_seen'] = endpoint['last_seen'] or ''
                set_if_empty(context['business'], 'hostname', endpoint['hostname'])
                set_if_empty(context['business'], 'asset_type', endpoint['asset_type'])
                set_if_empty(context['business'], 'owner', endpoint['owner_team'])
                set_if_empty(context['business'], 'criticality', endpoint['criticality'])
                set_if_empty(context['business'], 'site', endpoint['device_site'] or endpoint['site'])
                set_if_empty(context['l3'], 'vrf', endpoint['vrf'])
            if trace_port_candidate:
                l2['vlan_member_candidates'].append({
                    'interface_name': str(trace_port_candidate.get('port') or ''),
                    'description': str(trace_port_candidate.get('note') or ''),
                    'port_mode': '',
                    'tagging': '',
                    'source': 'locator_trace',
                    'mac_match': bool(result.get('mac')),
                    'mac_match_fresh': False,
                    'access_confirmed': False,
                    'evidence': ['trace_candidate'],
                })
            arp_row = None
            if auth_dev_set is None or auth_dev_set:
                arp_where = ['a.ip_address = ?']
                arp_params: list[Any] = [target_ip]
                if auth_dev_set is not None:
                    dev_list = sorted(auth_dev_set)
                    arp_where.append(f"a.device_id IN ({','.join('?' for _ in dev_list)})")
                    arp_params.extend(dev_list)
                elif norm_tenant:
                    arp_where.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?")
                    arp_params.append(norm_tenant)
                arp_row = conn.execute(
                    f'''SELECT a.mac_address, a.vlan_id, a.interface_name, a.last_updated,
                               d.hostname AS device_name, a.device_id
                        FROM arp_table a
                        LEFT JOIN devices d ON d.id = a.device_id
                        WHERE {' AND '.join(arp_where)}
                        ORDER BY a.last_updated DESC LIMIT 1''',
                    tuple(arp_params),
                ).fetchone()
            if arp_row:
                arp_interface_vlan = parse_vlan_id_from_interface(arp_row['interface_name'])
                arp_vlan = str(arp_row['vlan_id'] or arp_interface_vlan or '')
                set_if_empty(l2, 'mac', arp_row['mac_address'])
                if arp_vlan:
                    if not l2['vlan']:
                        l2['vlan'] = arp_vlan
                    if str(l2.get('vlan') or '') == arp_vlan and str( l2.get('vlan_source') or '').strip().lower() in {'', 'unknown', 'arp'}:
                        l2['vlan_source'] = 'arp_table' if arp_row['vlan_id'] else 'arp_interface'
                # An ARP interface is the router's L3 source interface. It is
                # never substituted for a physical endpoint port.
                l2['arp_device_id'] = str(arp_row['device_id'] or '')
                l2['arp_device'] = str(arp_row['device_name'] or arp_row['device_id'] or '')
                l2['arp_interface'] = str(arp_row['interface_name'] or '')
                context['freshness']['arp_last_updated'] = arp_row['last_updated'] or ''
            if result and result.get('mac'):
                set_if_empty(l2, 'mac', _format_mac(result['mac']))
            if arp_row and arp_vlan and arp_row['device_id']:
                vlan_candidates = _locator_vlan_member_candidates(
                    conn,
                    device_id=str(arp_row['device_id']),
                    vlan_id=arp_vlan,
                    target_mac=arp_row['mac_address'] or (result or {}).get('mac'),
                )
                candidate_by_port = {
                    normalize_interface_name(str(item.get('interface_name') or '')).lower(): item
                    for item in l2['vlan_member_candidates']
                    if item.get('interface_name')
                }
                for candidate in vlan_candidates:
                    candidate_key = normalize_interface_name( str(candidate.get('interface_name') or '')).lower()
                    if candidate_key in candidate_by_port:
                        existing = candidate_by_port[candidate_key]
                        existing.update(candidate)
                        continue
                    l2['vlan_member_candidates'].append(candidate)
                    candidate_by_port[candidate_key] = candidate
                confirmed_candidates = [ item for item in l2['vlan_member_candidates']  if item.get('access_confirmed')]
                if l2.get('port_confidence') == 'confirmed':
                    # A trace/SNMP endpoint with stronger terminal evidence
                    # must not be downgraded by the supplemental VLAN view.
                    pass
                elif len(confirmed_candidates) == 1:
                    confirmed_port = confirmed_candidates[0]
                    l2.update({
                        'switch_id': str(arp_row['device_id'] or ''),
                        'switch_name': str(arp_row['device_name'] or arp_row['device_id'] or ''),
                        'port': str(confirmed_port.get('interface_name') or ''),
                        'description': str(confirmed_port.get('description') or ''),
                        'admin_status': str(confirmed_port.get('admin_status') or ''),
                        'oper_status': str(confirmed_port.get('oper_status') or ''),
                        'mode': str(confirmed_port.get('port_mode') or ''),
                        'port_confidence': 'confirmed',
                        'port_source': 'current_mac_vlan_interface_evidence',
                    })
                    context['freshness']['mac_last_updated'] = ( confirmed_port.get('mac_match_last_updated') or '')
                elif len(confirmed_candidates) > 1:
                    l2['port_confidence'] = 'ambiguous'
                else:
                    # A current VLAN membership plus an exact, fresh FDB MAC
                    # hit identifies the interface where the switch learned
                    # the MAC, even when CMDB has not collected switchport
                    # mode. Surface that interface separately from a proven
                    # host-facing access port.
                    mac_mapped_physical_candidates = [
                        item for item in l2['vlan_member_candidates']
                        if item.get('mac_match_fresh')
                        and str(item.get('interface_type') or '').strip().lower()
                        in _TRACE_PHYSICAL_TYPES
                    ]
                    if len(mac_mapped_physical_candidates) == 1:
                        mac_mapped_port = mac_mapped_physical_candidates[0]
                        l2.update({
                            'switch_id': str(arp_row['device_id'] or ''),
                            'switch_name': str(arp_row['device_name'] or arp_row['device_id'] or ''),
                            'port': str(mac_mapped_port.get('interface_name') or ''),
                            'description': str(mac_mapped_port.get('description') or ''),
                            'admin_status': str(mac_mapped_port.get('admin_status') or ''),
                            'oper_status': str(mac_mapped_port.get('oper_status') or ''),
                            'mode': str(mac_mapped_port.get('port_mode') or ''),
                            'port_confidence': 'device_interface',
                            'port_source': 'current_fdb_vlan_interface_evidence',
                        })
                        context['freshness']['mac_last_updated'] = ( mac_mapped_port.get('mac_match_last_updated') or '')
                    elif len(mac_mapped_physical_candidates) > 1:
                        l2['port_confidence'] = 'ambiguous'
            switch_id = l2.get('switch_id') or ''
            port = l2.get('port') or ''
            if switch_id and port:
                interface_rows = conn.execute(
                    '''SELECT i.interface_name, i.description, i.admin_status, i.oper_status,
                              i.switchport_mode, i.access_vlan, i.native_vlan, i.allowed_vlans,
                              i.last_seen, v.vrf_name
                       FROM interfaces i
                       LEFT JOIN vrfs v ON v.id = i.vrf_id
                       WHERE i.device_id = ?''',
                    (switch_id,),
                ).fetchall()
                port_key = normalize_interface_name(str(port)).lower()
                matching_interfaces = [ row for row in interface_rows  if normalize_interface_name(str(row['interface_name'] or '')).lower() == port_key]
                interface = max(
                    matching_interfaces,
                    key=lambda row: (
                        str(row['oper_status'] or '').strip().lower() not in {'', 'unknown', '-', '--'},
                        str(row['admin_status'] or '').strip().lower() not in {'', 'unknown', '-', '--'},
                        bool(row['access_vlan'] or row['native_vlan'] or str(row['allowed_vlans'] or '').strip()),
                        bool(str(row['description'] or '').strip()),
                        str(row['last_seen'] or ''),
                    ),
                    default=None,
                )
                if interface:
                    interface_data = {key: interface[key] for key in interface.keys()}
                    for candidate in matching_interfaces:
                        for field in ('description', 'switchport_mode', 'access_vlan', 'native_vlan', 'allowed_vlans'):
                            current_value = str(interface_data.get(field) or '').strip().lower()
                            candidate_value = candidate[field]
                            if current_value in {'', 'unknown', '-', '--'} and candidate_value not in (None, ''):
                                interface_data[field] = candidate_value
                        for field in ('admin_status', 'oper_status'):
                            current_value = str(interface_data.get(field) or '').strip().lower()
                            candidate_value = str(candidate[field] or '').strip().lower()
                            if current_value in {'', 'unknown', '-', '--'} and candidate_value not in {'', 'unknown', '-', '--'}:
                                interface_data[field] = candidate[field]
                    l2.update({
                        'description': interface_data.get('description') or '',
                        'admin_status': interface_data.get('admin_status') or '',
                        'oper_status': interface_data.get('oper_status') or '',
                        'mode': interface_data.get('switchport_mode') or '',
                        'native_vlan': str(interface_data.get('native_vlan')) if interface_data.get('native_vlan') else '',
                        'allowed_vlans': interface_data.get('allowed_vlans') or '',
                    })
                    if not l2['vlan']:
                        interface_vlan = parse_vlan_id_from_interface(interface_data.get('interface_name'))
                        interface_vlan = interface_vlan or _parse_vlan_id(interface_data.get('access_vlan')) or _parse_vlan_id(interface_data.get('native_vlan'))
                        if interface_vlan:
                            l2['vlan'] = str(interface_vlan)
                            l2['vlan_source'] = 'interface_snapshot'
                    set_if_empty(context['l3'], 'vrf', interface_data.get('vrf_name'))
                    context['freshness']['interface_last_seen'] = interface_data.get('last_seen') or ''
                # Fill missing/unknown description or admin/oper status from the
                # latest successful CMDB interface inventory snapshot (e.g. CLI
                # `display interface brief` / `display interface description`).
                if (
                    not str(l2.get('description') or '').strip()
                    or str(l2.get('admin_status') or '').strip().lower() in {'', 'unknown', '-', '--'}
                    or str(l2.get('oper_status') or '').strip().lower() in {'', 'unknown', '-', '--'}
                ):
                    obs_rows = _ctx_savepoint_fetchall(
                        conn,
                        '''SELECT i.description, i.admin_status, i.oper_status, i.observed_at
                           FROM cmdb_device_interface_observations i
                           JOIN cmdb_collection_snapshots s
                             ON s.device_id = i.device_id
                            AND s.domain = 'interface_inventory'
                            AND s.successful_generation = i.generation
                           WHERE i.device_id = ?
                             AND LOWER(i.normalized_interface_name) = ?
                           ORDER BY i.observed_at DESC
                           LIMIT 1''',
                        (switch_id, port_key),
                        sp_name='_nexora_ctx_intf_obs',
                    )
                    obs_row = obs_rows[0] if obs_rows else None
                    if obs_row:
                        if not str(l2.get('description') or '').strip() and str(obs_row['description'] or '').strip():
                            l2['description'] = str(obs_row['description']).strip()
                        for status_field in ('admin_status', 'oper_status'):
                            current_val = str(l2.get(status_field) or '').strip().lower()
                            obs_val = str(obs_row[status_field] or '').strip()
                            if current_val in {'', 'unknown', '-', '--'} and obs_val.lower() not in {'', 'unknown', '-', '--'}:
                                l2[status_field] = obs_val
                # VLAN discovery can create an access-port row before the
                # interface-status collector has a CLI/IP snapshot for that
                # port, leaving admin/oper status as ``unknown``.  The
                # network monitor already has a fresher IF-MIB status for the
                # same device/port; use it as the fallback for the locator.
                telemetry_rows = conn.execute(
                    '''SELECT interface_name, status, ts
                       FROM interface_telemetry_raw
                       WHERE device_id = ?
                       ORDER BY ts DESC
                       LIMIT 500''',
                    (switch_id,),
                ).fetchall()
                telemetry = next( (  row for row in telemetry_rows  if normalize_interface_name(str(row['interface_name'] or '')).lower() == port_key ),  None,)
                telemetry_status = str(telemetry['status'] or '').strip().lower() if telemetry else ''
                if telemetry_status in {'up', 'down', 'testing'}:
                    if _interface_status_is_unknown(l2.get('admin_status')):
                        l2['admin_status'] = telemetry_status
                    if _interface_status_is_unknown(l2.get('oper_status')):
                        l2['oper_status'] = telemetry_status
                    if not context['freshness']['interface_last_seen'] or str(telemetry['ts'] or '') > str(context['freshness']['interface_last_seen']):
                        context['freshness']['interface_last_seen'] = telemetry['ts'] or ''
                # Physical access ports are intentionally not persisted by the
                # IP-bearing interface collector.  If no telemetry snapshot is
                # available, enrich this one locator response from the live
                # device while keeping the CMDB collection contract intact.
                if allow_live_interface_status and ( _interface_status_is_unknown(l2.get('admin_status'))  or _interface_status_is_unknown(l2.get('oper_status'))):
                    live_admin, live_oper = read_live_status(switch_id, port)
                    if not _interface_status_is_unknown(live_admin):
                        l2['admin_status'] = live_admin
                    if not _interface_status_is_unknown(live_oper):
                        l2['oper_status'] = live_oper
                    if not _interface_status_is_unknown(live_admin) or not _interface_status_is_unknown(live_oper):
                        context['freshness']['interface_last_seen'] = _beijing_now_iso()
            # Resolve the gateway SVI/VLANIF even when the endpoint is not
            # currently present in the access-switch tables.
            gateway_device_id = str(best_prefix['gateway_device_id'] or '') if best_prefix else ''
            gateway_ip = str(best_prefix['gateway'] or '') if best_prefix else ''
            if gateway_device_id:
                gateway_interfaces = conn.execute(
                    '''SELECT i.id, i.interface_name, i.primary_ip, i.ip_address,
                              i.admin_status, i.oper_status, i.last_seen, v.vrf_name,
                              d.hostname AS device_name
                       FROM interfaces i
                       LEFT JOIN vrfs v ON v.id = i.vrf_id
                       LEFT JOIN devices d ON d.id = i.device_id
                       WHERE i.device_id = ?''',
                    (gateway_device_id,),
                ).fetchall()
                current_vlan_id = _parse_vlan_id(l2.get('vlan'))
                gateway_interface = next(
                    (
                        row for row in gateway_interfaces
                        if (best_prefix and best_prefix['gateway_interface_id'] and row['id'] == best_prefix['gateway_interface_id'])
                        or (gateway_ip and gateway_ip in {row['primary_ip'], row['ip_address']})
                        or (current_vlan_id and parse_vlan_id_from_interface(row['interface_name']) == current_vlan_id)
                    ),
                    None,
                )
                if gateway_interface:
                    set_if_empty(context['l3'], 'gateway_device', gateway_interface['device_name'] or gateway_device_id)
                    set_if_empty(context['l3'], 'gateway_interface', gateway_interface['interface_name'])
                    set_if_empty(context['l3'], 'vrf', gateway_interface['vrf_name'])
                    gateway_vlan = parse_vlan_id_from_interface(gateway_interface['interface_name'])
                    if not l2['vlan'] and gateway_vlan:
                        l2['vlan'] = str(gateway_vlan)
                        l2['vlan_source'] = 'vlanif_interface'
                    context['freshness']['interface_last_seen'] = gateway_interface['last_seen'] or context['freshness']['interface_last_seen']
            resolved_site_id = str(best_prefix['site_id'] or '') if best_prefix else ''
            if not resolved_site_id and endpoint:
                resolved_site_id = str(endpoint['device_site_id'] or '')
            vlan_number = _parse_vlan_id(l2.get('vlan'))
            if vlan_number:
                vlan_where = ["vlan_id = ?", "(? = '' OR COALESCE(site_id, '') = ?)"]
                vlan_params: list[Any] = [vlan_number, resolved_site_id, resolved_site_id]
                if norm_tenant:
                    vlan_where.append("COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?")
                    vlan_params.append(norm_tenant)
                vlan_params.append(resolved_site_id)
                vlan_row = conn.execute(
                    f'''SELECT name FROM vlans
                        WHERE {' AND '.join(vlan_where)}
                        ORDER BY CASE WHEN COALESCE(site_id, '') = ? THEN 0 ELSE 1 END
                        LIMIT 1''',
                    tuple(vlan_params),
                ).fetchone()
                if vlan_row:
                    l2['vlan_name'] = vlan_row['name'] or ''
                bind_where = ["vlan_id = ?", "(site_id = ? OR (site_id = '' AND ? = ''))", "status <> 'retired'"]
                bind_params: list[Any] = [vlan_number, resolved_site_id, resolved_site_id]
                if norm_tenant:
                    bind_where.append("COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?")
                    bind_params.append(norm_tenant)
                binding_rows = conn.execute(
                    f'''SELECT business_system, department, owner, business_level
                        FROM vlan_business_bindings
                        WHERE {' AND '.join(bind_where)}
                        ORDER BY business_system''',
                    tuple(bind_params),
                ).fetchall()
                if binding_rows:
                    context['business']['business_systems'] = [row['business_system'] for row in binding_rows]
                    context['business']['department'] = context['business']['department'] or binding_rows[0]['department'] or ''
                    context['business']['owner'] = context['business']['owner'] or binding_rows[0]['owner'] or ''
                    context['business']['business_level'] = next(
                        (level for level in ('P1', 'P2', 'P3', 'P4') if any(row['business_level'] == level for row in binding_rows)),
                        '',
                    )
            # An asset's IP is not globally unique. Only consider the confirmed site,
            # and never replace an explicit device binding with another asset's IP.
            asset = None
            if resolved_site_id and ip_row and ip_row['status'] == 'active' and best_prefix:
                candidates = conn.execute(
                    '''SELECT a.asset_type, a.hostname, a.department, a.status, a.notes, a.site_id
                         FROM physical_assets a JOIN sites s ON s.id = a.site_id
                        WHERE a.site_id = ? AND s.tenant_id = ?
                          AND COALESCE(a.status, '') NOT IN ('retired', 'disposed', 'decommissioned')
                          AND COALESCE(a.lifecycle_status, '') NOT IN ('retired', 'disposed', 'decommissioned')
                          AND CASE WHEN ? <> '' THEN a.id = (
                              SELECT d.asset_id FROM devices d WHERE d.id = ? AND d.tenant_id = s.tenant_id
                          ) ELSE lower(trim(a.business_ip)) = lower(?) OR lower(trim(a.management_ip)) = lower(?) END
                        LIMIT 2''',
                    (resolved_site_id, best_prefix['tenant_id'], ip_row['device_id'] or '',
                     ip_row['device_id'], target_ip, target_ip),
                ).fetchall()
                if len(candidates) == 1:
                    asset = candidates[0]
            if asset:
                set_if_empty(context['business'], 'hostname', asset['hostname'])
                set_if_empty(context['business'], 'asset_type', asset['asset_type'])
                set_if_empty(context['business'], 'department', asset['department'])
                set_if_empty(context['business'], 'site', asset['site_id'])
                set_if_empty(context['business'], 'description', asset['notes'])
                if not context['address']['status']:
                    context['address']['status'] = asset['status'] or ''
            device_ids = {str(v) for v in (  l2.get('switch_id'), best_prefix['gateway_device_id'] if best_prefix else '' ) if v}
            if auth_dev_set is not None:
                device_ids &= auth_dev_set
            if device_ids:
                placeholders = ','.join('?' for _ in device_ids)
                backup = conn.execute(
                    f'''SELECT backup_time FROM config_backups
                        WHERE device_id IN ({placeholders})
                        ORDER BY backup_time DESC LIMIT 1''',
                    tuple(device_ids),
                ).fetchone()
                if backup:
                    context['business']['config_backup_at'] = backup['backup_time'] or ''
                if norm_tenant or auth_dev_set is not None:
                    alert_rows = conn.execute(
                        f'''SELECT id, severity, title, created_at, interface_name
                            FROM alert_events
                            WHERE resolved_at IS NULL
                              AND COALESCE(workflow_status, 'open') != 'suppressed'
                              AND device_id IN ({placeholders})
                            ORDER BY created_at DESC LIMIT 5''',
                        tuple(device_ids),
                    ).fetchall()
                else:
                    alert_rows = conn.execute(
                        f'''SELECT id, severity, title, created_at, interface_name
                            FROM alert_events
                            WHERE resolved_at IS NULL
                              AND COALESCE(workflow_status, 'open') != 'suppressed'
                              AND (device_id IN ({placeholders}) OR title LIKE ? OR message LIKE ?)
                            ORDER BY created_at DESC LIMIT 5''',
                        (*device_ids, f'%{target_ip}%', f'%{target_ip}%'),
                    ).fetchall()
                context['business']['open_alerts'] = [
                    { 'id': row['id'], 'severity': row['severity'], 'title': row['title'],  'created_at': row['created_at'], 'interface': row['interface_name'] or '',}
                    for row in alert_rows
                ]
            route_rows: list[Any] = []
            if auth_dev_set is None or auth_dev_set:
                rt_where = ['COALESCE(rt.active, 1) = 1']
                rt_params: list[Any] = []
                if auth_dev_set is not None:
                    dev_list = sorted(auth_dev_set)
                    rt_where.append(f"rt.device_id IN ({','.join('?' for _ in dev_list)})")
                    rt_params.extend(dev_list)
                elif norm_tenant:
                    rt_where.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?")
                    rt_params.append(norm_tenant)
                route_rows = list(conn.execute(
                    f'''SELECT rt.device_id, rt.destination, rt.next_hop, rt.protocol, rt.outgoing_interface,
                               rt.vrf_name, rt.last_updated, d.hostname AS device_name
                        FROM route_table rt
                        LEFT JOIN devices d ON d.id = rt.device_id
                        WHERE {' AND '.join(rt_where)}
                        ORDER BY rt.last_updated DESC LIMIT 1000''',
                    tuple(rt_params),
                ).fetchall())
            # Prefer live trace direct-gateway evidence (connected L3 hop /
            # gateway_candidates) over stale or upstream BGP entries in route_table.
            # ``result`` is optional: context-only callers (and the LLDP
            # uplink projection below) run without a live locate result.
            trace_result = result if isinstance(result, dict) else {}
            arp_source = trace_result.get('arp_source')
            trace_gateways = [ item for item in (trace_result.get('gateway_candidates') or [])  if isinstance(item, dict)]
            trace_l3_paths = [ item for item in (trace_result.get('l3_paths') or [])  if isinstance(item, dict)]
            connected_hop = next( (  hop for hop in trace_l3_paths  if str(hop.get('protocol') or '').strip().lower() in {'connected', 'direct', 'local'} ),  None,)
            primary_gw = trace_gateways[0] if trace_gateways else None
            observed_prefix = (
                str((primary_gw or {}).get('prefix') or '').strip()
                or str((connected_hop or {}).get('prefix') or '').strip()
                or str((arp_source.get('route_prefix') if isinstance(arp_source, dict) else '') or '').strip()
            )
            if observed_prefix:
                set_if_empty(context['address'], 'prefix', observed_prefix)
                try:
                    net_obj = ipaddress.ip_network(observed_prefix, strict=False)
                    set_if_empty(context['address'], 'netmask', str(net_obj.netmask))
                except ValueError:
                    pass
            if primary_gw or connected_hop:
                gw_dev_name = str((primary_gw or {}).get('device') or (connected_hop or {}).get('device') or '').strip()
                gw_dev_id = str((primary_gw or {}).get('device_id') or (connected_hop or {}).get('device_id') or '').strip()
                gw_iface = str((primary_gw or {}).get('interface') or (connected_hop or {}).get('interface') or '').strip()
                gw_vrf = str((primary_gw or {}).get('vrf') or (connected_hop or {}).get('vrf') or '').strip()
                set_if_empty(context['l3'], 'gateway_device', gw_dev_name)
                set_if_empty(context['l3'], 'gateway_device_id', gw_dev_id)
                set_if_empty(context['l3'], 'gateway_interface', gw_iface)
                set_if_empty(context['l3'], 'vrf', gw_vrf)
                if connected_hop:
                    context['l3'].update({
                        'next_hop': connected_hop.get('next_hop') or 'directly connected',
                        'route_source': connected_hop.get('protocol') or 'connected',
                        'route_interface': gw_iface or connected_hop.get('interface') or '',
                        'route_last_updated': connected_hop.get('collected_at') or '',
                    })
                if not context['l3'].get('gateway') and gw_dev_id:
                    gw_iface_norm = normalize_interface_name(gw_iface).lower() if gw_iface else ''
                    gw_ip_candidates = _ctx_savepoint_fetchall(
                        conn,
                        '''SELECT interface_name, ip_address, ip_prefix_length
                           FROM interfaces
                           WHERE device_id = ?
                             AND ip_address IS NOT NULL AND ip_address != '' ''',
                        (gw_dev_id,),
                        sp_name='_nexora_ctx_gw_ifaces',
                    )
                    gw_ip_candidates.extend(_ctx_savepoint_fetchall(
                        conn,
                        '''SELECT i.interface_name, i.ip_address, i.ip_prefix_length
                           FROM cmdb_device_interface_observations i
                           JOIN cmdb_collection_snapshots s
                             ON s.device_id = i.device_id
                            AND s.domain = 'interface_inventory'
                            AND s.successful_generation = i.generation
                           WHERE i.device_id = ?
                             AND i.ip_address IS NOT NULL AND i.ip_address != '' ''',
                        (gw_dev_id,),
                        sp_name='_nexora_ctx_gw_obs',
                    ))
                    matched_gw_ip = ''
                    for cand in gw_ip_candidates:
                        cand_ip = str(cand['ip_address'] or '').strip()
                        if not cand_ip:
                            continue
                        cand_norm = normalize_interface_name(str(cand['interface_name'] or '')).lower()
                        if gw_iface_norm and cand_norm == gw_iface_norm:
                            matched_gw_ip = cand_ip
                            break
                        cand_plen = cand['ip_prefix_length']
                        if cand_plen is not None and ip_obj is not None:
                            try:
                                cand_net = ipaddress.ip_network(f'{cand_ip}/{int(cand_plen)}', strict=False)
                                if cand_net.version == ip_obj.version and ip_obj in cand_net:
                                    matched_gw_ip = cand_ip
                            except (ValueError, TypeError):
                                pass
                    if matched_gw_ip:
                        context['l3']['gateway'] = matched_gw_ip
            best_route = _select_best_route(
                route_rows,
                ip_obj,
                gateway_device_id=str( (best_prefix['gateway_device_id'] if best_prefix else '')  or context['l3'].get('gateway_device_id')  or ''),
                access_device_id=str(l2.get('switch_id') or ''),
            )
            if best_route and not connected_hop:
                context['l3'].update({
                    'next_hop': best_route['next_hop'] or '',
                    'route_source': best_route['protocol'] or '',
                    'route_interface': best_route['outgoing_interface'] or '',
                    'route_last_updated': best_route['last_updated'] or '',
                })
                set_if_empty(context['l3'], 'vrf', best_route['vrf_name'])
                set_if_empty(context['l3'], 'gateway_device', best_route['device_name'])
                # A connected/direct route identifies the device that owns the
                # target subnet, i.e. the gateway. Record its id so the LLDP
                # uplink projection below can run even when the Prefix has no
                # configured gateway_device_id (interface-generated Prefixes).
                if str(best_route['protocol'] or '').strip().lower() in {'connected', 'direct', 'local', 'c'}:
                    set_if_empty(context['l3'], 'gateway_device_id', str(best_route['device_id'] or ''))
            # Build only an evidence-backed access-switch -> gateway path from LLDP topology.
            path: list[dict[str, Any]] = []
            if l2.get('mac'):
                path.extend([  {'kind': 'ip', 'label': target_ip, 'detail': context['address']['type'] or 'IP'},  {'kind': 'mac', 'label': l2['mac'], 'detail': 'ARP'}, ])
            if l2.get('switch_name') or l2.get('switch_id'):
                path.append({  'kind': 'access',  'label': l2.get('switch_name') or l2.get('switch_id'),  'detail': l2.get('port') or '', })
            if l2.get('vlan'):
                path.append({  'kind': 'vlan',  'label': f"VLAN {l2['vlan']}",  'detail': l2.get('vlan_name') or l2.get('vlan_source') or '', })
            access_id = str(l2.get('switch_id') or '')
            # Interface-generated Prefixes usually have no configured
            # gateway_device_id; fall back to the gateway device resolved from
            # live trace / connected-route evidence above.
            gateway_id = ( (str(best_prefix['gateway_device_id'] or '') if best_prefix else '')  or str(context['l3'].get('gateway_device_id') or ''))
            if access_id and gateway_id and access_id == gateway_id:
                # A directly routed subnet can have its gateway SVI on the
                # same switch as the endpoint. In that case there is no
                # access-to-gateway BFS to run, but the switch can still have
                # an LLDP uplink to a distribution/core neighbor.
                link_rows = _load_locator_topology_links(conn, access_id, tenant_id=norm_tenant, authorized_device_ids=auth_dev_set)
                upstream_candidates: list[tuple[str, str, str, str]] = []
                seen_candidates: set[tuple[str, str, str, str]] = set()
                endpoint_port_key = normalize_interface_name(str(l2.get('port') or '')).lower()
                for link in link_rows:
                    source_id = str(link['source_device_id'] or '')
                    target_id = str(link['target_device_id'] or '')
                    if source_id == access_id:
                        candidate = ( target_id,  link['target_hostname'] or target_id,  link['source_port'] or '',  link['target_port'] or '',)
                    elif target_id == access_id:
                        candidate = ( source_id,  link['source_hostname'] or source_id,  link['target_port'] or '',  link['source_port'] or '',)
                    else:
                        continue
                    neighbor_id, neighbor_name, local_port, neighbor_port = candidate
                    if not neighbor_id:
                        continue
                    if endpoint_port_key and normalize_interface_name(str(local_port or '')).lower() == endpoint_port_key:
                        continue
                    candidate_key = (
                        neighbor_id,
                        normalize_interface_name(str(local_port or '')).lower(),
                        normalize_interface_name(str(neighbor_port or '')).lower(),
                        str(neighbor_name or '').lower(),
                    )
                    if candidate_key in seen_candidates:
                        continue
                    seen_candidates.add(candidate_key)
                    upstream_candidates.append(candidate)
                if upstream_candidates:
                    context['l3']['upstream_devices'] = [
                        { 'device': neighbor_name or neighbor_id,  'device_id': neighbor_id,  'port': local_port or '',  'peer_port': neighbor_port or '',}
                        for neighbor_id, neighbor_name, local_port, neighbor_port in upstream_candidates
                    ]
                path.append({  'kind': 'gateway',  'label': context['l3']['gateway_device'] or gateway_id,  'detail': context['l3']['gateway_interface'] or '', })
            elif access_id and gateway_id and access_id != gateway_id:
                link_rows = _load_locator_topology_links(conn, access_id, tenant_id=norm_tenant, authorized_device_ids=auth_dev_set)
                adjacency: dict[str, list[tuple[str, str, str, str]]] = {}
                for link in link_rows:
                    source_id = str(link['source_device_id'] or '')
                    target_id = str(link['target_device_id'] or '')
                    if not source_id or not target_id:
                        continue
                    adjacency.setdefault(source_id, []).append((  target_id, link['target_hostname'] or target_id,  link['source_port'] or '', link['target_port'] or '', ))
                    adjacency.setdefault(target_id, []).append((  source_id, link['source_hostname'] or source_id,  link['target_port'] or '', link['source_port'] or '', ))
                queue: list[tuple[str, list[tuple[str, str, str, str]]]] = [(access_id, [])]
                visited = {access_id}
                device_hops: list[tuple[str, str, str, str]] | None = None
                while queue and device_hops is None:
                    current, current_path = queue.pop(0)
                    if current == gateway_id:
                        device_hops = current_path
                        break
                    if len(current_path) >= 8:
                        continue
                    for neighbor_id, neighbor_name, local_port, neighbor_port in adjacency.get(current, []):
                        if neighbor_id in visited:
                            continue
                        visited.add(neighbor_id)
                        next_path = current_path + [(neighbor_id, neighbor_name, local_port, neighbor_port)]
                        if neighbor_id == gateway_id:
                            device_hops = next_path
                            break
                        queue.append((neighbor_id, next_path))
                if device_hops:
                    context['l3']['upstream_devices'] = [
                        { 'device': device_name or device_id,  'device_id': device_id,  'port': local_port or '',  'peer_port': neighbor_port or '',}
                        for device_id, device_name, local_port, neighbor_port in device_hops
                    ]
                    path_device_ids = {item[0] for item in device_hops}
                    # LLDP gives adjacency, not traffic direction.  A device
                    # that is not on the selected access-to-gateway path is
                    # therefore a peer/other neighbor, not a downstream device.
                    context['l3']['adjacent_devices'] = [
                        { 'device': neighbor_name or neighbor_id,  'device_id': neighbor_id,  'port': local_port or '',  'peer_port': neighbor_port or '',}
                        for neighbor_id, neighbor_name, local_port, neighbor_port in adjacency.get(access_id, [])
                        if neighbor_id not in path_device_ids
                    ]
                    for index, (device_id, device_name, local_port, neighbor_port) in enumerate(device_hops):
                        is_gateway = device_id == gateway_id
                        path.append({
                            'kind': 'gateway' if is_gateway else 'transit',
                            'label': device_name or device_id,
                            'detail': ( f"{local_port} ↔ {neighbor_port}" if local_port or neighbor_port else ''),
                        })
            if context['address']['prefix']:
                path.append({  'kind': 'network',  'label': context['address']['prefix'],  'detail': context['address']['purpose'] or context['address']['network_type'] or '', })
            context['path'] = path
        finally:
            conn.close()
    except Exception as exc:
        logger.debug(f"[IPLocator] context aggregation error for {target_ip}: {exc}")
    return context
