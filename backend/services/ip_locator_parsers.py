"""ARP, MAC and routing-context normalization for IP location."""
from core.tenant_policy import DEFAULT_TENANT_ID
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from services.vlan_discovery_service import parse_vlan_id_from_interface
from typing import Any
import ipaddress
import re
_MAC_NORMALIZE_RE = re.compile(r'[.\-:\s]')
# ``_targeted_mac_query`` historically returned only a list.  Keep that
# list-compatible contract for existing callers while attaching structured
# lookup metadata for the IP locator response.  A subclass is used instead of
# changing the return shape so older integrations/tests that compare the
# result directly with a list continue to work.
_MAC_LOOKUP_STATUSES = frozenset({  'not_attempted', 'disabled', 'unsupported', 'query_failed',  'not_found', 'found', })

class _QueryRecords(list[dict[str, Any]]):
    def __init__( self,  records: list[dict[str, Any]] | None = None,  status: dict[str, Any] | None = None,) -> None:
        super().__init__(records or [])
        self.status: dict[str, Any] = dict(status or {})

class _MacQueryRecords(_QueryRecords):
    """List of MAC records with non-sensitive lookup status metadata."""

class _NeighborQueryRecords(_QueryRecords):
    """List-compatible neighbor result with non-sensitive collection status."""

class _LocatorSnapshotRecords(_QueryRecords):
    """Bounded full-table snapshot rows plus their completeness status."""
_LOCATOR_SNAPSHOT_MAX_BYTES = 2_000_000
_LOCATOR_SNAPSHOT_MAX_RECORDS = 20_000
_LOCATOR_SNAPSHOT_TRUNCATION_MARKERS = ( "--more--",  "--- more ---",  "press any key",  "output truncated",  "result truncated",)

def _snapshot_output_size(category: dict[str, Any]) -> tuple[int, str]:
    outputs = [ str(item.get("output") or "")  for item in category.get("raw_outputs") or []  if isinstance(item, dict)]
    text = "\n".join(outputs)
    return len(text.encode("utf-8", errors="replace")), text

def _mac_lookup_status(
    device_info: dict,
    status: str,
    *,
    command: str = '',
    reason: str = '',
    error_code: str = '',
    record_count: int = 0,
    port: str = '',
    vlan: str = '',
) -> dict[str, Any]:
    """Build a stable, credential-free MAC lookup status object."""
    normalized_status = status if status in _MAC_LOOKUP_STATUSES else 'query_failed'
    return {
        'status': normalized_status,
        'device_id': str(device_info.get('id') or ''),
        'device': str(device_info.get('hostname') or device_info.get('ip_address') or ''),
        'command': str(command or ''),
        'record_count': int(record_count or 0),
        'port': str(port or ''),
        'vlan': str(vlan or ''),
        'reason': str(reason or ''),
        'error_code': str(error_code or ''),
    }

def _mac_query_result(
    device_info: dict,
    records: list[dict[str, Any]] | None,
    status: str,
    *,
    command: str = '',
    reason: str = '',
    error_code: str = '',
) -> _MacQueryRecords:
    """Return records and status while preserving list semantics."""
    rows = list(records or [])
    first = rows[0] if rows else {}
    metadata = _mac_lookup_status(
        device_info,
        status,
        command=command,
        reason=reason,
        error_code=error_code,
        record_count=len(rows),
        port=str(first.get('port') or ''),
        vlan=str(first.get('vlan') or ''),
    )
    return _MacQueryRecords(rows, metadata)
_MAC_UNSUPPORTED_OUTPUT_MARKERS = (
    'unrecognized command', 'unknown command', 'command not found',
    'not supported', 'unsupported', 'invalid input', 'invalid command',
    'incomplete command', 'wrong parameter', 'too many parameters',
    '% invalid', '% incomplete', 'does not exist',
)

def _mac_output_is_unsupported(output: str) -> bool:
    normalized = str(output or '').strip().lower()
    return bool(normalized and any(marker in normalized for marker in _MAC_UNSUPPORTED_OUTPUT_MARKERS))
_MAC_NOT_FOUND_MARKERS = ( 'no matching', 'no entry', 'no records', 'table is empty',  'total entries: 0', 'no mac address found',)
_MAC_TABLE_HEADER_MARKERS = ( 'mac address', 'mac-address', 'destination address', 'vlan id',  'port/nickname', 'aging',)

def _mac_output_status(output: str) -> str:
    normalized = str(output or '').strip().lower()
    if not normalized:
        return 'query_failed'
    if _mac_output_is_unsupported(normalized):
        return 'unsupported'
    if any(marker in normalized for marker in _LOCATOR_SNAPSHOT_TRUNCATION_MARKERS):
        return 'parse_incomplete'
    if any(marker in normalized for marker in _MAC_NOT_FOUND_MARKERS + _MAC_TABLE_HEADER_MARKERS):
        return 'not_found'
    return 'parse_incomplete'
# ARP 行正则：匹配 IP、MAC（各种分隔格式）和接口
_ARP_LINE_RE = re.compile(
    r'(?P<ip>(?:\d{1,3}\.){3}\d{1,3})'          # IP 地址
    r'.*?'
    r'(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}'  # xxxx.xxxx.xxxx
    r'|[0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}'
    r'[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2})'  # xx:xx:xx:xx:xx:xx
    r'.*?'
    r'(?P<intf>\S+)\s*$'                          # 最后一个非空字段 = 接口
)
# MAC 表行正则：匹配 VLAN、MAC、类型、端口
_MAC_LINE_RE = re.compile(
    r'(?:^|\s)(?P<vlan>\d{1,4})\s+'
    r'(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}'
    r'|[0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}'
    r'[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2}[:\-][0-9a-fA-F]{2})\s+'
    r'(?P<type>\S+)\s+'
    r'(?P<port>\S+)'
)

def _normalize_mac(mac: str) -> str:
    """将各种格式的 MAC 地址统一为小写无分隔符的 12 位十六进制。"""
    if not mac:
        return ''
    cleaned = _MAC_NORMALIZE_RE.sub('', mac.strip()).lower()
    return cleaned if len(cleaned) == 12 else ''
_MAC_TOKEN_RE = re.compile(
    r'(?<![0-9a-fA-F])'
    r'(?:[0-9a-fA-F]{4}(?:[.\-:][0-9a-fA-F]{4}){2}'
    r'|[0-9a-fA-F]{2}(?:[:\-][0-9a-fA-F]{2}){5}'
    r'|[0-9a-fA-F]{12})'
    r'(?![0-9a-fA-F])'
)
_MAC_TABLE_PORT_PREFIXES = (
    'gigabitethernet', 'fastethernet', 'tengigabitethernet',
    'twentyfivegigabitethernet', 'fortygigabitethernet',
    'hundredgigabitethernet', 'xgigabitethernet',
    'ethernet', 'ge', 'gi', 'xge', 'te', 'fa', 'eth',
    'eth-trunk', 'port-channel', 'bridge-aggregation', 'po',
    'ae', 'bagg', 'trunk', 'vlanif', 've',
)
_MAC_TABLE_ENTRY_TYPES = frozenset({  'dynamic', 'static', 'blackhole', 'black-hole', 'secure',  'sticky', 'learned', 'self', 'd', 's', 'l', })

def _looks_like_mac_table_port(token: str) -> bool:
    """Return whether a CLI token looks like a switch MAC-table port."""
    value = str(token or '').strip(' ,;')
    lower = value.lower()
    return bool( value  and any(lower.startswith(prefix) for prefix in _MAC_TABLE_PORT_PREFIXES)  and any(char.isdigit() for char in lower))

def _mac_table_vlan(token: str) -> str:
    value = str(token or '').strip('[](),;')
    if value.isdigit() and 0 < int(value) <= 4094:
        return value
    return ''

def _parse_mac_table_line(line: str) -> dict[str, str] | None:
    """Parse common Cisco/Huawei/H3C MAC-table row layouts.

    Cisco commonly prints ``VLAN MAC TYPE PORT`` while Huawei VRP prints
    ``MAC VLAN ... PORT TYPE``.  The old parser only supported the former,
    which silently discarded valid Huawei rows.
    """
    parts = str(line or '').split()
    if not parts:
        return None
    mac_index = next( (index for index, token in enumerate(parts) if _MAC_TOKEN_RE.fullmatch(token)),  None,)
    if mac_index is None:
        return None
    mac = _normalize_mac(parts[mac_index])
    if not mac:
        return None
    vlan = ''
    for index in (mac_index + 1, mac_index - 1):
        if 0 <= index < len(parts):
            vlan = _mac_table_vlan(parts[index])
            if vlan:
                break
    if not vlan:
        for index, token in enumerate(parts):
            if abs(index - mac_index) <= 3:
                vlan = _mac_table_vlan(token)
                if vlan:
                    break
    port = ''
    port_index = None
    for index in range(mac_index + 1, len(parts)):
        if _looks_like_mac_table_port(parts[index]):
            port = parts[index].strip(' ,;')
            port_index = index
            break
    if not port:
        for index in range(mac_index - 1, -1, -1):
            if _looks_like_mac_table_port(parts[index]):
                port = parts[index].strip(' ,;')
                port_index = index
                break
    if not port:
        return None
    entry_type = ''
    type_indexes = []
    if port_index is not None:
        type_indexes.extend(range(port_index + 1, len(parts)))
    type_indexes.extend(range(mac_index + 1, len(parts)))
    type_indexes.extend(range(mac_index - 1, -1, -1))
    for index in type_indexes:
        token = parts[index].strip(' ,;')
        if token.lower() in _MAC_TABLE_ENTRY_TYPES:
            entry_type = token
            break
    return { 'mac': mac,  'vlan': vlan,  'port': port,  'type': entry_type,}

def _record_value(record: dict[str, Any], *names: str) -> Any:
    """Read a parsed CLI field regardless of parser casing/alias conventions."""
    if not isinstance(record, dict):
        return ''
    by_lower_name = {str(key).lower(): value for key, value in record.items()}
    for name in names:
        value = record.get(name, by_lower_name.get(name.lower(), ''))
        if value not in (None, ''):
            if isinstance(value, (list, tuple)):
                return value[0] if value else ''
            return value
    return ''

def _normalize_arp_record(record: dict[str, Any], device_info: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize NTC/TextFSM and vendor fallback records into one ARP shape."""
    ip_raw = _record_value(record, 'ip', 'ip_address', 'address', 'ipaddr', 'ip_addr')
    mac_raw = _record_value( record,  'mac', 'mac_address', 'hardware_address', 'destination_address',  'hardware', 'lladdr',)
    try:
        ip_addr = str(ip_raw or '').strip()
        parsed_ip = ipaddress.ip_address(ip_addr)
        if parsed_ip.version != 4:
            return None
    except ValueError:
        return None
    mac_norm = _normalize_mac(str(mac_raw or ''))
    if not mac_norm:
        return None
    interface = _record_value( record, 'interface', 'intf', 'port', 'local_interface',  'destination_port',)
    normalized = {
        'ip': ip_addr,
        'mac': mac_norm,
        'interface': str(interface or '').strip(),
        'source_device_id': device_info.get('id'),
        'source_device': device_info.get('hostname') or device_info.get('ip_address'),
    }
    vrf_context_status, vrf_value = _explicit_vrf_context(record, device_info)
    context_fallback = { 'local_context_key': device_info.get('_arp_context_key') or '',  'local_context_name': device_info.get('_arp_context_name') or '',}
    local_context_key, local_context_name = _raw_arp_local_context(record, context_fallback)
    context_type = { 'explicit_global': 'global',  'explicit_vrf': 'vrf',  'unknown': 'unknown',}.get(vrf_context_status, 'unknown')
    if context_type == 'global' and not local_context_key:
        local_context_key = str(device_info.get('_arp_context_key') or 'global').strip()
    context_source = str( _record_value(record, 'context_source')  or device_info.get('_arp_context_source')  or 'cli').strip().lower()
    normalized['context_source'] = context_source if context_source in {'cli', 'snmp'} else 'cli'
    normalized['context_type'] = context_type
    normalized['local_context_key'] = local_context_key
    normalized['local_context_name'] = local_context_name
    normalized['vrf_context_status'] = vrf_context_status
    normalized['vrf'] = vrf_value
    entry_type = _record_value(record, 'type', 'entry_type', 'arp_type', 'kind')
    flags = _record_value(record, 'flags', 'flag', 'arp_flags')
    if entry_type not in (None, ''):
        normalized['type'] = str(entry_type).strip()
    if flags not in (None, ''):
        normalized['flags'] = str(flags).strip()
    proxy_value = _record_value(record, 'is_proxy', 'proxy_arp', 'proxy')
    local_value = _record_value(record, 'is_local', 'is_self', 'local')
    is_proxy = (
        str(proxy_value).strip().lower() in {'1', 'true', 'yes', 'proxy'}
        or 'proxy' in str(entry_type or '').strip().lower()
        or 'proxy' in str(flags or '').strip().lower()
        or bool(re.search(r'(?<![a-z])p(?![a-z])', str(flags or '').strip().lower()))
    )
    if is_proxy:
        normalized['is_proxy'] = True
    is_local = (
        str(local_value).strip().lower() in {'1', 'true', 'yes', 'local', 'self'}
        or str(entry_type or '').strip().lower() in {'local', 'self', 'receive', 'device'}
        or bool(re.search(r'(?<![a-z])l(?![a-z])', str(flags or '').strip().lower()))
    )
    if is_local:
        normalized['is_local'] = True
    vlan_raw = _record_value(record, 'vlan_id', 'vlan', 'vid', 'vlanid')
    try:
        vlan_id = int(str(vlan_raw).strip())
        if 1 <= vlan_id <= 4094:
            normalized['vlan'] = str(vlan_id)
            normalized['vlan_source'] = 'arp_vid'
    except (TypeError, ValueError):
        interface_vlan = parse_vlan_id_from_interface(normalized['interface'])
        if interface_vlan:
            normalized['vlan'] = str(interface_vlan)
            normalized['vlan_source'] = 'arp_interface'
    return normalized

def _explicit_vrf_context( record: dict[str, Any], device_info: dict[str, Any] | None = None,) -> tuple[str, str]:
    """Keep an explicit VRF claim separate from a missing/default context."""
    context_status = str(_record_value(record, 'vrf_context_status') or '').strip().lower()
    if context_status in {'explicit_global', 'global'}:
        return 'explicit_global', ''
    raw = _record_value( record, 'vrf_id', 'vrf_name', 'vrf', 'vpn_instance', 'routing_instance',  'virtual_router', 'address_space', 'vrf_context',)
    if isinstance(raw, dict):
        raw = raw.get('vrf_id') or raw.get('vrf_name') or raw.get('vrf_context')
    value = str(raw or '').strip()
    if context_status == 'explicit_vrf' and value:
        return 'explicit_vrf', value
    if not value:
        return 'unknown', ''
    platform = str( (device_info or {}).get('profile_parser_platform')  or (device_info or {}).get('platform')  or '').strip().lower()
    if value in {'--', '-'}:
        if platform.startswith('h3c_comware') and value == '--':
            return 'explicit_global', ''
        return 'unknown', ''
    normalized = value.lower().replace('-', '_').replace(' ', '_')
    if normalized in {'global', 'global_table', 'default', 'default_vrf', 'public', '_public_'}:
        # Generic aliases are not proof that two device contexts share the
        # platform Global space. A vendor parser may mark a validated sentinel
        # explicitly; otherwise preserve the observation as unresolved.
        return 'unknown', ''
    if normalized in {'unknown', 'n_a', 'na', '--', 'none', 'null'}:
        return 'unknown', ''
    if value:
        return 'explicit_vrf', value
    return 'unknown', ''

def _endpoint_vrf_key(record: dict[str, Any]) -> tuple[str, str] | None:
    """Return a comparable VRF key only when the source states it explicitly."""
    context_status, vrf_value = _explicit_vrf_context(record)
    if context_status == 'explicit_global':
        return ('explicit_global', '')
    if context_status == 'explicit_vrf' and vrf_value:
        return ('explicit_vrf', vrf_value.strip().casefold())
    return None

def _canonical_endpoint_vrf_key( conn, tenant_id: str, vrf_key: tuple[str, str] | None,) -> tuple[str, str] | None:
    """Canonicalize an explicit VRF name/id to the tenant's VRF id."""
    if vrf_key is None or vrf_key[0] == 'explicit_global':
        return vrf_key
    value = str(vrf_key[1] or '').strip().casefold()
    if not value:
        return None
    rows = conn.execute(
        """SELECT id FROM vrfs
             WHERE COALESCE(tenant_id, 'tenant-default') = ?
               AND (LOWER(id) = ? OR LOWER(vrf_name) = ?)""",
        (str(tenant_id or DEFAULT_TENANT_ID), value, value),
    ).fetchall()
    ids = {str(row['id'] or '') for row in rows if row['id']}
    if len(ids) != 1:
        return None
    return ('explicit_vrf', next(iter(ids)))

def endpoint_vlan_vrf_key( conn, tenant_id: str, site_id: str, vlan: Any,) -> tuple[str, str] | None:
    """Resolve a VLAN to a VRF only when active IPAM associations are unique.

    L2 MAC tables normally have no VRF column.  A site/tenant/VLAN may supply
    an association key when all active, VLAN-linked prefixes resolve to the
    same canonical VRF id.  The returned key is for matching only; it does not
    change the source observation's unknown VRF context.
    """
    normalized_tenant = str(tenant_id or DEFAULT_TENANT_ID).strip()
    normalized_site = str(site_id or '').strip()
    vlan_id = _parse_vlan_id(vlan)
    if not normalized_tenant or not normalized_site or vlan_id is None:
        return None
    rows = conn.execute(
        """SELECT p.vrf_id, v.vrf_name, v.tenant_id AS vrf_tenant_id
             FROM prefixes p
             JOIN vlans vl ON vl.id = p.vlan_id
             LEFT JOIN vrfs v ON v.id = p.vrf_id
            WHERE COALESCE(p.tenant_id, 'tenant-default') = ?
              AND COALESCE(p.site_id, '') = ?
              AND COALESCE(vl.tenant_id, 'tenant-default') = ?
              AND COALESCE(vl.site_id, '') = ?
              AND vl.vlan_id = ?
              AND LOWER(COALESCE(vl.status, 'active')) = 'active'
              AND COALESCE(p.is_active, 1) = 1
              AND LOWER(COALESCE(p.status, 'active')) = 'active'""",
        (normalized_tenant, normalized_site, normalized_tenant, normalized_site, vlan_id),
    ).fetchall()
    if not rows:
        return None
    keys: set[tuple[str, str]] = set()
    for row in rows:
        vrf_id = str(row['vrf_id'] or '').strip()
        if not vrf_id:
            keys.add(('explicit_global', ''))
            continue
        vrf_tenant_id = str(row['vrf_tenant_id'] or '').strip()
        if ( not row['vrf_name']  or (vrf_tenant_id and vrf_tenant_id != normalized_tenant)):
            return None
        keys.add(('explicit_vrf', vrf_id))
    return next(iter(keys)) if len(keys) == 1 else None

def _endpoint_vlan_key(value: Any) -> str:
    vlan_id = _parse_vlan_id(value)
    return str(vlan_id) if vlan_id is not None else ''

def _canonical_endpoint_ip(value: Any) -> str:
    text = str(value or '').strip().split('/', 1)[0].strip()
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return ''
_ARP_OUTPUT_MAC_RE = re.compile( r'(?i)(?:[0-9a-f]{4}[.:-]){2}[0-9a-f]{4}|'  r'(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|'  r'(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])')
_ARP_OUTPUT_IP_RE = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
_ARP_INTERFACE_RE = re.compile( r'(?i)^(?:[a-z][a-z0-9-]*(?:[/.:][a-z0-9-]+)+|'  r'(?:vlan|vlanif|loopback|lo|bvi|bridge)\d+)$')

def _parse_arp_output_fallback(output: str, device_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse common Cisco/Huawei/H3C ARP rows when TextFSM has no match."""
    records: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None
    def flush_pending() -> None:
        nonlocal pending
        if pending is None:
            return
        record = _normalize_arp_record(pending, device_info)
        if record:
            records.append(record)
        pending = None
    for raw_line in str(output or '').splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if pending and re.fullmatch(r'\d{1,4}', line):
            vlan_id = int(line)
            if 1 <= vlan_id <= 4094:
                pending['vlan'] = line
                flush_pending()
                continue
        ip_match = _ARP_OUTPUT_IP_RE.search(line)
        mac_match = _ARP_OUTPUT_MAC_RE.search(line)
        if not ip_match or not mac_match:
            if pending and (line.startswith('Total:') or line.startswith('-')):
                flush_pending()
            continue
        flush_pending()
        suffix_tokens = line[mac_match.end():].split()
        interface = ''
        interface_index = -1
        for index, token in enumerate(suffix_tokens):
            candidate = token.strip('(),[]')
            if _ARP_INTERFACE_RE.match(candidate):
                interface = candidate
                interface_index = index
                break
        vlan = ''
        # H3C/Huawei commonly output: IP MAC VID Interface. Cisco ARP rows
        # have ARPA/age fields here, so only accept the adjacent numeric VID.
        if interface_index > 0:
            candidate_vlan = suffix_tokens[interface_index - 1].strip('(),[]')
            if candidate_vlan.isdigit() and 1 <= int(candidate_vlan) <= 4094:
                vlan = candidate_vlan
        pending = {
            'ip': ip_match.group(0),
            'mac': mac_match.group(0),
            'interface': interface,
            'vlan': vlan,
            'type': next(
                (
                    token.strip('(),[]')
                    for token in line[mac_match.end():].split()
                    if token.strip('(),[]').lower() in {'dynamic', 'static', 'proxy', 'local', 'self', 'permanent'}
                ),
                '',
            ),
            'flags': ''.join( flag for flag, pattern in (  ('P', r'(?<![a-z])p(?![a-z])'),  ('L', r'(?<![a-z])l(?![a-z])'), )  if re.search(pattern, line.lower())),
        }
    flush_pending()
    return records

def _format_mac(mac12: str) -> str:
    """将 12 位 hex 格式化为 xxxx.xxxx.xxxx（Cisco 风格）方便阅读。"""
    if len(mac12) != 12:
        return mac12
    return f'{mac12[0:4]}-{mac12[4:8]}-{mac12[8:12]}'

def _parse_vlan_id(value: Any) -> int | None:
    try:
        vlan_id = int(str(value or '').strip())
    except (TypeError, ValueError):
        return None
    return vlan_id if 1 <= vlan_id <= 4094 else None
_BEIJING_TZ = timezone(timedelta(hours=8))

def _beijing_now_iso() -> str:
    return datetime.now(_BEIJING_TZ).replace(microsecond=0).isoformat()

def _age_seconds(value: Any) -> int | None:
    if not value:
        return None
    try:
        observed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=_BEIJING_TZ)
        return max(0, int((datetime.now(timezone.utc) - observed.astimezone(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None
_ARP_UNSUPPORTED_OUTPUT_MARKERS = (
    'unrecognized command', 'unknown command', 'command not found',
    'not supported', 'unsupported', 'invalid input', 'invalid command',
    'incomplete command', 'wrong parameter', 'too many parameters',
    '% invalid', '% incomplete',
)
_ARP_NOT_FOUND_MARKERS = ( 'no matching arp', 'no arp entry', 'no matching entry',  'no entry found', 'arp entry not found', 'not found',  'no matching records', 'table is empty',)
_ARP_TABLE_HEADER_MARKERS = ( 'internet address', 'ip address', 'protocol address', 'hardware address',  'arp table', 'address         age',)

def _arp_output_status(output: Any) -> str:
    normalized = str(output or '').strip().lower()
    if not normalized:
        return 'query_failed'
    if any(marker in normalized for marker in _ARP_UNSUPPORTED_OUTPUT_MARKERS):
        return 'unsupported'
    if any(marker in normalized for marker in _ARP_NOT_FOUND_MARKERS):
        return 'not_found'
    if any(marker in normalized for marker in _ARP_TABLE_HEADER_MARKERS):
        return 'not_found'
    return 'parse_incomplete'

def _mac_table_record(parsed: dict, device_info: dict) -> dict:
    return {
        'mac': parsed['mac'],
        'port': parsed['port'],
        'vlan': parsed['vlan'],
        'vlan_source': 'mac_table',
        'type': parsed['type'],
        'switch_id': device_info.get('id'),
        'switch_name': device_info.get('hostname') or device_info.get('ip_address'),
    }

def _parse_mac_output(output: str, target_mac: str, device_info: dict) -> list[dict]:
    """解析 MAC 表输出，提取匹配目标 MAC 的记录。"""
    records = []
    for line in output.splitlines():
        parsed = _parse_mac_table_line(line)
        if not parsed or parsed['mac'] != target_mac:
            continue
        records.append(_mac_table_record(parsed, device_info))
    return records

def _raw_arp_local_context(record: dict[str, Any], fallback: dict[str, Any]) -> tuple[str, str]:
    """Retain parser-reported context keys when no trusted mapping stamps a type."""
    raw_key = _record_value(
        record,
        "local_context_key", "vrf_id", "vrf_name", "vrf", "vpn_instance",
        "routing_instance", "routing_context", "virtual_router", "address_space",
        "vrf_context",
    )
    if isinstance(raw_key, dict):
        raw_key = ( raw_key.get("local_context_key") or raw_key.get("vrf_id")  or raw_key.get("vrf_name") or raw_key.get("vrf_context"))
    key = str(raw_key or "").strip()
    if not key:
        key = str(fallback.get("local_context_key") or "").strip()
    raw_name = _record_value( record, "local_context_name", "routing_context_name", "vrf_name", "vpn_instance_name",)
    name = str(raw_name or fallback.get("local_context_name") or "").strip()
    return key, name
