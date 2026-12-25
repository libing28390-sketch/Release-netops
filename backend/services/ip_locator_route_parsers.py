"""Offline parsers for interface IPs, routing tables and structured route profiles."""
from typing import Any
import ipaddress
import re
# ── 设备接口 IP 采集 ──────────────────────────────────────

def _parse_brief_interface_ips(output: str, device_info: dict) -> list[dict]:
    records = []
    dev_id = device_info.get('id', '')
    dev_name = device_info.get('hostname') or device_info.get('ip_address') or ''
    ipv4_re = re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})')
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        if any(kw in line.lower() for kw in ('interface', 'ip-address', 'ok?', 'method', 'status', 'protocol', 'physical')):
            continue
        match = ipv4_re.search(line)
        if not match:
            continue
        ip = match.group(1)
        if ip in ('0.0.0.0', '255.255.255.255'):
            continue
        if ip.startswith('169.254.'):
            continue
        parts = line.split()
        intf_name = parts[0] if parts else 'unknown'
        mask = '255.255.255.255'
        ip_col = match.group(0)
        if '/' in ip_col and ip_col.startswith(ip):
            prefix_len = ip_col.split('/')[1]
            try:
                pl = int(prefix_len)
                mask = _int_to_netmask(pl)
            except ValueError:
                pass
        else:
            for part in parts[1:]:
                if '/' in part and part.startswith(ip):
                    prefix_len = part.split('/')[1]
                    try:
                        pl = int(prefix_len)
                        mask = _int_to_netmask(pl)
                    except ValueError:
                        pass
                    break
        records.append({  'ip': ip,  'mask': mask,  'interface': intf_name,  'device_id': dev_id,  'device_name': dev_name, })
    return records

def _parse_detailed_interface_ips(output: str, platform: str, device_info: dict) -> list[dict]:
    records = []
    dev_id = device_info.get('id', '')
    dev_name = device_info.get('hostname') or device_info.get('ip_address') or ''
    current_intf = None
    # Matches interface headers
    # Cisco style: GigabitEthernet1 is up
    cisco_intf_re = re.compile(r"^([A-Za-z0-9\/\.\-\:]+)\s+is\s+(up|down|administratively|testing)", re.IGNORECASE)
    # Huawei style: GigabitEthernet0/0/0 current state : UP
    huawei_intf_re = re.compile(r"^([A-Za-z0-9\/\.\-\:]+)\s+current\s+state\s*:", re.IGNORECASE)
    # Matches Internet Address (IP + mask length or subnet mask)
    # e.g., Internet address is 10.1.67.6/24
    # e.g., Internet address is 10.1.67.6, Subnet mask is 255.255.255.0
    ip_re = re.compile(r"Internet\s+[aA]ddress\s+is\s+(\d+\.\d+\.\d+\.\d+)(?:/(\d+))?(?:,\s+Subnet\s+mask\s+is\s+(\d+\.\d+\.\d+\.\d+))?", re.IGNORECASE)
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        cisco_match = cisco_intf_re.match(line)
        if cisco_match:
            current_intf = cisco_match.group(1)
            continue
        huawei_match = huawei_intf_re.match(line)
        if huawei_match:
            current_intf = huawei_match.group(1)
            continue
        ip_match = ip_re.search(line)
        if ip_match and current_intf:
            ip = ip_match.group(1)
            prefix_len = ip_match.group(2)
            sub_mask = ip_match.group(3)
            if ip in ('0.0.0.0', '255.255.255.255') or ip.startswith('169.254.'):
                continue
            mask = '255.255.255.255'
            if prefix_len:
                try:
                    pl = int(prefix_len)
                    mask = _int_to_netmask(pl)
                except ValueError:
                    pass
            elif sub_mask:
                mask = sub_mask
            records.append({  'ip': ip,  'mask': mask,  'interface': current_intf,  'device_id': dev_id,  'device_name': dev_name, })
    return records
# ── 路由表解析与采集 ─────────────────────────────────────

def _int_to_netmask(prefix_len: int) -> str:
    """把前缀长度 (0-32) 转换为子网掩码字符串。"""
    mask = (0xffffffff >> (32 - prefix_len)) << (32 - prefix_len)
    return f"{(mask >> 24) & 0xff}.{(mask >> 16) & 0xff}.{(mask >> 8) & 0xff}.{mask & 0xff}"
_ROUTE_PROTOCOL_ALIASES = {
    'c': 'connected', 'connected': 'connected', 'direct': 'connected',
    'directly connected': 'connected', 'l': 'local', 'local': 'local',
    's': 'static', 'static': 'static', 'p': 'periodic_static',
    'periodic static': 'periodic_static', 'u': 'user_static',
    'user static': 'user_static', 'o': 'ospf', 'ospf': 'ospf',
    'b': 'bgp', 'bgp': 'bgp', 'ebgp': 'bgp', 'ibgp': 'bgp',
    'd': 'eigrp', 'eigrp': 'eigrp',
    'r': 'rip', 'rip': 'rip', 'i': 'isis', 'isis': 'isis',
    'is-is': 'isis', 'h': 'nhrp', 'nhrp': 'nhrp', 'lisp': 'lisp',
    'a': 'application', 'application': 'application',
}

def normalize_route_protocol(value: object) -> str:
    """Map Cisco codes and vendor protocol names to one canonical value."""
    raw = re.sub(r'[^a-z0-9 -]+', ' ', str(value or '').strip().lower())
    raw = re.sub(r'\s+', ' ', raw).strip()
    if not raw:
        return 'unknown'
    base = raw.split()[0]
    return _ROUTE_PROTOCOL_ALIASES.get(raw, _ROUTE_PROTOCOL_ALIASES.get(base, base))

def parse_routing_table(output: str, platform: str) -> list[dict]:
    """解析完整的 show ip route / display ip routing-table 输出，提取前缀、掩码、下一跳、出接口和协议类型。"""
    platform = platform.lower()
    routes = []
    # ── Huawei/H3C ──
    if any(p in platform for p in ('huawei', 'vrp', 'comware', 'h3c', 'hp')):
        current_destination = ''
        for line in output.splitlines():
            tokens = line.split()
            if not tokens:
                continue
            # VRP5/VRP8 tabular output has either a destination column or a
            # blank continuation row for ECMP routes. Keep the last
            # destination so all routes in the table reach NSOT.
            if '/' in tokens[0] and re.match(r'^\d+\.\d+\.\d+\.\d+/\d+$', tokens[0]):
                destination = tokens[0]
                fields = tokens[1:]
                current_destination = destination
            else:
                destination = current_destination
                fields = tokens
            # Comware versions differ here: VRP-style output includes a Flags
            # column (6 fields after the destination), while H3C/HP output
            # commonly omits it (5 fields after the destination).
            if not destination or len(fields) < 5:
                continue
            if len(fields) >= 6:
                proto, preference, cost, _flags, next_hop, interface = fields[:6]
            else:
                proto, preference, cost, next_hop, interface = fields[:5]
            if not preference.isdigit() or not cost.isdigit():
                continue
            dest, mask_len_str = destination.split('/', 1)
            netmask = _int_to_netmask(int(mask_len_str))
            routes.append({
                'prefix': dest,
                'mask': netmask,
                'next_hop': "directly connected" if proto.lower() == 'direct' else next_hop,
                'protocol': normalize_route_protocol(proto),
                'interface': interface,
                'metric': int(cost),
                'preference': int(preference),
            })
        return routes
    # ── Juniper ──
    if 'juniper' in platform or 'junos' in platform:
        current_dest = None
        current_mask = None
        current_protocol = 'static'
        for line in output.splitlines():
            m_dest = re.search(r'(\d+\.\d+\.\d+\.\d+)/(\d+)', line)
            if m_dest:
                current_dest = m_dest.group(1)
                current_mask = _int_to_netmask(int(m_dest.group(2)))
                protocol_match = re.search(r'\*\[\s*([^/\]]+)', line)
                current_protocol = normalize_route_protocol( protocol_match.group(1) if protocol_match else 'static')
                continue
            if current_dest and ('Next hop:' in line or 'via' in line):
                m_nh = re.search(r'Next hop:\s+([^\s,]+)\s+via\s+(\S+)|via\s+(\S+)', line)
                if m_nh:
                    if m_nh.group(1) and m_nh.group(2):
                        nh = m_nh.group(1)
                        intf = m_nh.group(2)
                    else:
                        nh = "directly connected"
                        intf = m_nh.group(3)
                    routes.append({  'prefix': current_dest,  'mask': current_mask,  'next_hop': nh,  'protocol': current_protocol,  'interface': intf,  'metric': 0 })
        return routes
    # ── Cisco IOS / Default ──
    current_subnet = None
    last_dest = None
    last_mask = None
    last_proto = None
    for line in output.splitlines():
        line = line.strip()
        m_subnet = re.search(r'^(\d+\.\d+\.\d+\.\d+)/(\d+)\s+is\s+subnetted', line)
        if m_subnet:
            current_subnet = m_subnet.group(2)
            continue
        m_route = re.search( r'^(?P<proto>[A-Za-z])\*?(?:\s+(?P<qualifier>IA|EX2|E2|E1|L1|L2))?\s+'  r'(?P<dest>\d+\.\d+\.\d+\.\d+)(?P<mask_len_part>/\d+)?',  line)
        if m_route:
            gd = m_route.groupdict()
            proto = normalize_route_protocol( f"{gd['proto']} {gd.get('qualifier') or ''}")
            dest = gd['dest']
            mask_len_part = gd['mask_len_part']
            if mask_len_part:
                mask_len = int(mask_len_part.strip('/'))
            else:
                mask_len = int(current_subnet) if current_subnet else 32
            netmask = _int_to_netmask(mask_len)
            rest_of_line = line[m_route.end():].strip()
            next_hop = ""
            interface = ""
            if 'directly connected' in rest_of_line or 'is directly connected' in rest_of_line:
                next_hop = "directly connected"
                parts = [p.strip() for p in rest_of_line.replace('is directly connected', '').replace('directly connected', '').split(',')]
                for p in reversed(parts):
                    p_clean = p.replace('via', '').strip()
                    if p_clean and p_clean[0].isalpha():
                        interface = p_clean
                        break
            elif 'via' in rest_of_line:
                parts = [p.strip() for p in rest_of_line.split('via')[1].split(',')]
                if parts:
                    next_hop = parts[0]
                    if len(parts) > 1:
                        last_part = parts[-1]
                        if last_part and last_part[0].isalpha():
                            interface = last_part
            if next_hop:
                routes.append({  'prefix': dest,  'mask': netmask,  'next_hop': next_hop,  'protocol': proto,  'interface': interface,  'metric': 0 })
                last_dest = dest
                last_mask = netmask
                last_proto = proto
                continue
        if last_dest:
            next_hop = ""
            interface = ""
            if 'directly connected' in line or 'is directly connected' in line:
                next_hop = "directly connected"
                parts = [p.strip() for p in line.replace('is directly connected', '').replace('directly connected', '').split(',')]
                for p in reversed(parts):
                    p_clean = p.replace('via', '').strip()
                    if p_clean and p_clean[0].isalpha():
                        interface = p_clean
                        break
            elif 'via' in line:
                parts = [p.strip() for p in line.split('via')[1].split(',')]
                if parts:
                    next_hop = parts[0]
                    if len(parts) > 1:
                        last_part = parts[-1]
                        if last_part and last_part[0].isalpha():
                            interface = last_part
            if next_hop:
                routes.append({  'prefix': last_dest,  'mask': last_mask,  'next_hop': next_hop,  'protocol': last_proto,  'interface': interface,  'metric': 0 })
                continue
            elif line:
                # If we encounter a non-empty line that doesn't match a next-hop,
                # we have moved past the multi-path block. Clear state.
                last_dest = None
                last_mask = None
                last_proto = None
    return routes

def _normalize_profile_route_records( device_id: str,  vrf_name: str,  records: list[dict],) -> list[dict]:
    """Normalize Registry/TextFSM route aliases to the route-cache contract."""
    def first_value(record: dict, *keys: str) -> Any:
        for key in keys:
            value = record.get(key)
            if value is not None and value != '':
                return value
        return None
    def optional_int(value: Any) -> int | None:
        if value is None or value == '':
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    normalized_routes: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            return []
        raw_prefix = str(first_value(record, 'prefix', 'destination', 'network') or '').strip()
        prefix_length_value = first_value(record, 'prefix_length', 'prefix_len', 'mask_length')
        prefix_length = str(prefix_length_value if prefix_length_value is not None else '').strip()
        raw_mask_value = first_value(record, 'mask', 'netmask')
        raw_mask = str(raw_mask_value if raw_mask_value is not None else '').strip()
        if raw_prefix and '/' in raw_prefix:
            network_value = raw_prefix
        elif raw_prefix and prefix_length:
            network_value = f'{raw_prefix}/{prefix_length}'
        elif raw_prefix and raw_mask:
            network_value = f'{raw_prefix}/{raw_mask}'
        else:
            return []
        try:
            network = ipaddress.ip_network(network_value, strict=False)
        except ValueError:
            return []
        metric = optional_int(first_value(record, 'metric', 'cost'))
        preference = optional_int(first_value(record, 'preference', 'distance'))
        next_hop = str( record.get('next_hop')  or record.get('nexthop')  or record.get('next_hop_ip')  or record.get('nexthop_ip')  or '').strip()
        interface = str( record.get('interface')  or record.get('outgoing_interface')  or record.get('nexthop_if')  or '').strip()
        # These fields are required by the published route action contract.
        # Treat incomplete parser rows as a failed collection so the caller
        # preserves the previous successful VRF snapshot.
        if not next_hop or not interface:
            return []
        normalized_routes.append({
            'device_id': device_id,
            'vrf_name': vrf_name,
            'prefix': str(network.network_address),
            'mask': str(network.prefixlen),
            'next_hop': next_hop,
            'protocol': str(record.get('protocol') or record.get('route_type') or '').strip(),
            'interface': interface,
            'metric': metric if metric is not None else 0,
            'preference': preference,
        })
    return normalized_routes
