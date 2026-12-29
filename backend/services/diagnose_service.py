import asyncio
import ipaddress
import json
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
from netmiko import ConnectHandler
from core.interface_utils import normalize_interface_name
from database import get_db_connection
from services.connectivity_service import _load_device, run_probe_async
from services.ip_locator_service import _build_ssh_params, _send_command
from services.diagnosis_scope import DiagnosisScope, DiagnosisScopeError


# Isolate blocking interface polling from the application default executor.
_INTERFACE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='npa-interface')


class DeviceConnectionError(Exception):
    pass
logger = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))
_MAC_RE = re.compile(r'([0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}|(?:[0-9a-fA-F]{2}[:\-]){5}[0-9a-fA-F]{2})')
_HUAWEI_PLATFORMS = ('huawei', 'vrp', 'comware', 'h3c')

def _is_huawei(platform: str) -> bool:
    p = (platform or '').lower()
    return any(t in p for t in _HUAWEI_PLATFORMS)

def _is_juniper(platform: str) -> bool:
    p = (platform or '').lower()
    return 'juniper' in p or 'junos' in p

def _dev_hop(dev: dict, hop: int, status: str, detail: str, **extra) -> dict:
    return {
        "hop": hop, "ip": dev.get('ip_address'), "device_name": dev.get('hostname') or dev.get('ip_address'),
        "device_id": dev['id'], "device_type": dev.get('role') or 'router', "status": status, "detail": detail, **extra,
    }

def _target_hop(hop: int, ip: str, status: str, detail: str) -> dict:
    return {"hop": hop, "ip": ip, "device_name": "目标主机", "device_id": None, "device_type": "unknown", "status": status, "detail": detail}

def _route_source_from_text(text: str) -> str:
    low = (text or '').lower()
    if 'ospf' in low:
        return 'OSPF'
    if any(t in low for t in ('bgp', ' b ', 'ibgp', 'ebgp')):
        return 'BGP'
    if 'rip' in low:
        return 'RIP'
    if 'eigrp' in low:
        return 'EIGRP'
    return 'Static/Connected'

def _vendor_cmd(kind: str, platform: str, *, target_ip: str = '', vrf: str | None = None, intf: str = '') -> str | None:
    p = (platform or 'cisco_ios').lower()
    has_vrf = bool(vrf and vrf != 'default')
    hw, jun = _is_huawei(platform), _is_juniper(platform)
    if kind == 'vrf':
        return "display ip vpn-instance" if hw else ("show instance" if jun else "show vrf")
    if kind == 'route':
        if hw:
            return f"display ip routing-table vpn-instance {vrf} {target_ip}" if has_vrf else f"display ip routing-table {target_ip}"
        if jun:
            return f"show route table {vrf}.inet.0 {target_ip}" if has_vrf else f"show route {target_ip}"
        return f"show ip route vrf {vrf} {target_ip}" if has_vrf else f"show ip route {target_ip}"
    if kind == 'cef':
        if p == 'ruijie_rgos':
            return None
        if hw:
            return f"display fib vpn-instance {vrf} {target_ip}" if has_vrf else f"display fib {target_ip}"
        if jun:
            return f"show route forwarding-table destination {target_ip} table {vrf}" if has_vrf else f"show route forwarding-table destination {target_ip}"
        return f"show ip cef vrf {vrf} {target_ip}" if has_vrf else f"show ip cef {target_ip}"
    if kind == 'bgp':
        if hw:
            return f"display bgp ipv4 unicast vpn-instance {vrf} routing-table {target_ip}" if has_vrf else f"display bgp ipv4 unicast routing-table {target_ip}"
        if jun:
            return f"show route table {vrf} protocol bgp {target_ip}" if has_vrf else f"show route protocol bgp {target_ip}"
        return f"show ip bgp vrf {vrf} {target_ip}" if has_vrf else f"show ip bgp {target_ip}"
    if kind == 'ha':
        return "display vrrp brief" if hw else ("show vrrp summary" if jun else ("show vrrp brief" if p == 'ruijie_rgos' else "show standby brief"))
    if kind == 'intf':
        return f"display interface {intf}" if hw else (f"show interfaces {intf}" if jun else f"show interface {intf}")
    if kind == 'cpu':
        return "display cpu-usage" if hw else ("show system statistics" if jun else "show processes cpu")
    if kind == 'mem':
        return "display memory-usage" if hw else ("show system memory" if jun else "show memory")
    if kind == 'acl':
        return f"display traffic-policy applied interface {intf}" if hw else (f"show configuration interfaces {intf}" if jun else f"show ip interface {intf} | include access-list")
    if kind == 'arp':
        if hw:
            return f"display arp vpn-instance {vrf} | include {target_ip}" if has_vrf else f"display arp | include {target_ip}"
        if jun:
            return f"show arp table {vrf} no-resolve | match {target_ip}" if has_vrf else f"show arp no-resolve | match {target_ip}"
        return f"show ip arp vrf {vrf} {target_ip}" if has_vrf else f"show ip arp {target_ip}"
    if kind == 'lldp':
        return "display lldp neighbor" if hw else "show lldp neighbors"
    return None

async def _execute_registry_diagnostic_action(device: dict, action_code: str, *, parameters: dict | None = None, include_raw_output: bool = False) -> dict | None:
    if not device.get('id') or not device.get('platform_profile_id'):
        return None
    from services.platform_registry_service import execute_platform_action
    user = {'id': f'diagnose:{device.get("id")}', 'username': 'diagnose-service', 'role': 'Operator', 'tenant_id': device.get('tenant_id') or ''}
    try:
        return await asyncio.to_thread(execute_platform_action, str(device['id']), action_code, user=user, parameters=parameters, include_raw_output=include_raw_output)
    except Exception as exc:
        logger.debug("Registry diagnostic action failed device=%s action=%s: %s", device.get('id'), action_code, exc)
        return {'success': False, 'error_code': 'REGISTRY_ACTION_FAILED', 'error': str(exc), 'records': []}

def _normalize_link_status(value: object) -> str:
    raw = str(value or '').strip().lower()
    if not raw:
        return 'unknown'
    if any(t in raw for t in ('administratively down', 'admin down', 'shutdown', 'disabled', 'inactive', 'err-disabled', 'down')) or raw in {'notconnect', 'not connected', 'unconnected', 'dead'}:
        return 'down'
    if raw in {'up', 'connected', 'forwarding', 'selected', 'active'} or raw.startswith('up'):
        return 'up'
    return 'unknown'

def _counter_value(value: object) -> int:
    try:
        return max(0, int(float(str(value or '0').strip() or '0')))
    except (TypeError, ValueError):
        return 0

def _interface_health(raw_phy: str, raw_protocol: str, admin_status: str, oper_status: str) -> tuple[str, list[str]]:
    reasons: list[str] = []
    phy, proto = str(raw_phy or '').strip().lower(), str(raw_protocol or '').strip().lower()
    if admin_status == 'down':
        reasons.append('PHY/admin 状态为 down（可能是 shutdown）' if '*' in phy or 'admin' in phy else 'PHY 状态为 down')
    if oper_status == 'down':
        reasons.append('Protocol/oper 状态为 down')
    if phy and phy not in {'up', 'down'}:
        reasons.append(f'PHY 状态异常：{raw_phy}')
    if proto and proto not in {'up', 'down'}:
        reasons.append(f'Protocol 状态异常：{raw_protocol}')
    if admin_status == 'down' or oper_status == 'down':
        return 'down', reasons
    return ('degraded' if reasons else 'up'), reasons

def _record_value(record: dict, *keys: str) -> str:
    norm = {str(k).strip().replace('-', '_').upper(): v for k, v in (record or {}).items()}
    for k in keys:
        val = norm.get(str(k).strip().replace('-', '_').upper())
        if val is not None and str(val).strip():
            return str(val).strip()
    return ''

def _interface_snapshot(device_id):
    from services.operational_data_service import collect_operational_data
    device = _load_device(device_id)
    if not device:
        raise LookupError('device unavailable')
    payload = collect_operational_data(device, categories=['interfaces'], auth_role='auto')
    cat = next((c for c in (payload.get('categories') or []) if c.get('key') == 'interfaces'), {})
    return device, payload, cat


def _interface_state(device_id, interface_name, snapshot):
    device, payload, cat = snapshot
    try:
        wanted = normalize_interface_name(interface_name).lower()
        for rec in (cat.get('records') or []):
            raw_name = _record_value(rec, 'INTERFACE', 'NAME', 'PORT', 'IFNAME')
            if normalize_interface_name(raw_name).lower() != wanted:
                continue
            raw_phy = _record_value(rec, 'PHY', 'STATUS', 'LINK', 'ADMIN_STATUS', 'LINK_STATUS')
            raw_proto = _record_value(rec, 'PROTO', 'PROTOCOL', 'OPER_STATUS', 'OPERATE_STATUS')
            admin, oper = _normalize_link_status(raw_phy), _normalize_link_status(raw_proto)
            in_err = _counter_value(_record_value(rec, 'INERRORS', 'IN_ERRORS', 'INPUT_ERRORS'))
            out_err = _counter_value(_record_value(rec, 'OUTERRORS', 'OUT_ERRORS', 'OUTPUT_ERRORS'))
            health, reasons = _interface_health(raw_phy, raw_proto, admin, oper)
            if in_err or out_err:
                reasons.append(f'错误计数非零：in={in_err}, out={out_err}')
                if health == 'up':
                    health = 'degraded'
            return {
                'state': 'down' if health == 'down' else ('up' if health in {'up', 'degraded'} else 'unknown'),
                'health': health, 'anomaly': bool(reasons or in_err or out_err), 'anomaly_reasons': reasons,
                'source': 'live_textfsm', 'device_id': device_id, 'device_name': device.get('hostname') or device_id,
                'interface_name': raw_name or interface_name, 'admin_status': admin, 'oper_status': oper,
                'physical_status': raw_phy or 'unknown', 'protocol_status': raw_proto or 'unknown',
                'error_counters': {'input_errors': in_err, 'output_errors': out_err},
                'last_seen': payload.get('collected_at') or '',
            }
        return {'state': 'unknown', 'source': 'live_textfsm_no_matching_interface', 'device_id': device_id, 'interface_name': interface_name}
    except Exception as exc:
        logger.info('Interface refresh failed for %s %s: %s', device_id, interface_name, exc)
        return {'state': 'unknown', 'source': 'live_textfsm_error', 'error': str(exc), 'device_id': device_id, 'interface_name': interface_name}

async def _validate_path_interfaces(hops: list[dict], endpoint_state: dict | None = None, *, scope: DiagnosisScope) -> dict:
    targets: dict[tuple[str, str], dict] = {}
    def leaves(nodes):
        for node in nodes:
            if node.get('paths'):
                yield from leaves(node['paths'])
            else:
                yield node

    for hop in leaves(hops or []):
        dev_id = str(hop.get('device_id') or '').strip()
        for raw_if in (hop.get('egress_interfaces') or [hop.get('interface_name')]):
            iface = str(raw_if or '').strip()
            if dev_id and iface:
                targets[(dev_id, normalize_interface_name(iface).lower())] = {
                    'device_id': dev_id, 'interface_name': iface, 'device_name': hop.get('device_name') or dev_id,
                    'hop': hop.get('hop'), 'kind': 'path_egress',
                }
    if endpoint_state and endpoint_state.get('source') != 'live_textfsm' and endpoint_state.get('device_id') and endpoint_state.get('interface_name'):
        key = (str(endpoint_state['device_id']), normalize_interface_name(endpoint_state['interface_name']).lower())
        targets[key] = {
            'device_id': str(endpoint_state['device_id']), 'interface_name': endpoint_state['interface_name'],
            'device_name': endpoint_state['device_name'], 'kind': 'target_access',
        }
    groups = {}
    for item in targets.values():
        scope.check(item['device_id'])
        groups.setdefault(item['device_id'], []).append(item)
    slots = asyncio.Semaphore(4)

    async def collect(device_id, items):
        async with slots:
            try:
                loop = asyncio.get_running_loop()
                pending = loop.run_in_executor(_INTERFACE_POOL, copy_context().run, _interface_snapshot, device_id)
                snapshot = await asyncio.wait_for(pending, 20)
            except Exception:
                logger.warning('Interface snapshot unavailable for %s', device_id, exc_info=True)
                snapshot = None
            records = []
            for item in items:
                state = (_interface_state(device_id, item['interface_name'], snapshot) if snapshot
                         else {'state': 'unknown', 'source': 'live_textfsm_error'})
                records.append({**item, **state, 'collected_at': _beijing_now_iso(), 'is_cached': False})
            return records

    batches = await asyncio.gather(*(collect(dev, items) for dev, items in groups.items()))
    records = [r for batch in batches for r in batch]
    return {
        'records': records, 'down': [r for r in records if r.get('state') == 'down'],
        'degraded': [r for r in records if r.get('health') == 'degraded'],
        'unknown': [r for r in records if r.get('state') == 'unknown'],
        'source': 'live_textfsm', 'collected_at': _beijing_now_iso(), 'is_cached': False,
    }

def _mark_endpoint_down(hops: list[dict], target_ip: str, endpoint_state: dict) -> list[dict]:
    ep_name = endpoint_state.get('device_name') or endpoint_state.get('device_id') or '最后一跳接入交换机'
    ep_port = endpoint_state.get('interface_name') or '接入端口'
    detail = f"最后一跳 {ep_name} {ep_port} 当前为 DOWN （admin={endpoint_state.get('admin_status', 'unknown')}, oper={endpoint_state.get('oper_status', 'unknown')}）"
    target_hop = next((h for h in reversed(hops) if str(h.get('ip') or '').strip() == target_ip.strip()), None)
    if target_hop:
        target_hop.update({'status': 'timeout', 'detail': f"{detail}；历史 ARP/MAC 记录不代表当前可达"})
        prev = hops[:hops.index(target_hop)]
        if prev:
            prev[-1].update({'status': 'blocked', 'detail': detail})
        return hops
    if hops:
        hops[-1].update({'status': 'blocked', 'detail': detail})
    hops.append(_target_hop((hops[-1].get('hop', 0) + 1) if hops else 1, target_ip, 'timeout', f"{detail}；历史 ARP/MAC 记录不代表当前可达"))
    return hops

def _classify_acl_evidence(output: str, source_ip: str, target_ip: str, protocol: str, port: int, *, direction: str = 'egress') -> dict:
    raw = str(output or '').strip()
    low = raw.lower()
    ev = {
        'direction': direction, 'source_ip': source_ip, 'target_ip': target_ip,
        'protocol': str(protocol or '').upper(), 'port': int(port or 0),
        'decision': 'unknown', 'reason': 'ACL 命令无有效输出，不能据此判定未配置或放行。',
    }
    if not raw:
        return ev
    if any(m in low for m in ('invalid input', 'unrecognized command', 'unknown command', 'error:', 'permission denied', 'timed out')):
        ev['reason'] = 'ACL 命令执行失败或设备不支持，策略状态未知。'
        return ev
    if any(m in low for m in ('not configured', 'not applied', 'no access list', 'no access-list', 'no traffic policy', 'traffic policy is not')):
        return {**ev, 'decision': 'not_configured', 'reason': f'{direction} 方向未发现已应用的 ACL/流量策略。'}
    flow_tokens = [source_ip.lower(), target_ip.lower(), str(protocol or '').lower()] + ([str(port)] if port else [])
    # Do not combine IPs and verdicts from unrelated ACL lines.
    for line in low.splitlines():
        tokens = line.replace(',', ' ').split()
        if not source_ip or not target_ip or source_ip not in tokens or target_ip not in tokens:
            continue
        if tokens.index(source_ip) >= tokens.index(target_ip) or protocol.lower() not in tokens:
            continue
        tail = tokens[tokens.index(target_ip) + 1:]
        if protocol.upper() != 'ICMP' and not any(
            token == 'eq' and tail[i+1:i+2] == [str(port)] for i, token in enumerate(tail)
        ):
            continue
        action = next((word for word in tokens if word in ('deny','drop','discard','reject','permit','allow','accept')), None)
        if action:
            return {**ev, 'decision': 'review_required', 'reason': f'{direction} 方向命中候选规则 {action}，需复核优先级与实际绑定。'}
    if any(m in low for m in ('access-group', 'access-list', 'traffic-policy', 'traffic policy', 'firewall filter', 'filter input', 'filter output')):
        return {**ev, 'decision': 'review_required', 'reason': f'{direction} 方向检测到策略绑定，但当前输出不足以完成规则级五元组模拟；待补采规则体后再判定。检索键：{", ".join(t for t in flow_tokens if t)}'}
    ev['reason'] = 'ACL 输出未包含可识别的未配置声明、策略绑定或五元组匹配结果。'
    return ev

def _derive_evidence_quality(diag_context: dict, path_interface_evidence: dict, *, return_path_status: str) -> dict:
    gaps: list[str] = []
    if not (path_interface_evidence or {}).get('records'):
        gaps.append('未采集到路径接口实时状态')
    elif (path_interface_evidence or {}).get('unknown'):
        gaps.append('部分路径接口实时状态未知')
    for key, msg in (('cef_verified', 'FIB/CEF 转发面证据未知'), ('acl_verified', 'ACL/策略五元组判定未知'), ('perf_warning', '接口计数器或设备性能证据未知')):
        if diag_context.get(key) is None:
            gaps.append(msg)
    if diag_context.get('ha_observed') and diag_context.get('ha_verified') is not True:
        gaps.append('已发现冗余组，但未确认对端角色')
    if return_path_status not in ('collected', 'same_device'):
        gaps.append('回程路径未完成实时验证')
    return {'gaps': gaps, 'confidence_cap': 70 if gaps else 100, 'status': 'unknown' if gaps else 'complete'}

def _annotate_hop_interfaces(hops: list[dict]) -> list[dict]:
    out: list[dict] = []
    for hop in (hops or []):
        item = dict(hop)
        ing = item.get('ingress_interface') or ''
        egr = item.get('egress_interface') or item.get('interface_name') or ''
        item.update({'ingress_interface': ing, 'egress_interface': egr, 'interface_evidence_status': 'complete' if (ing and egr) else ('partial' if (ing or egr) else 'unknown')})
        out.append(item)
    return out

_IOS_ENTRY = re.compile(r'^[ \t]*Routing entry for[ \t]+([^\s,]+)', re.I | re.M)


def _ios_target_block(output: str, target_ip: str) -> str:
    """Only consider descriptors of the longest matching IOS routing entry."""
    entries = list(_IOS_ENTRY.finditer(output))
    if not entries:
        return output
    target = ipaddress.ip_address(target_ip)
    matches = []
    for index, entry in enumerate(entries):
        try:
            network = ipaddress.ip_network(entry[1], strict=False)
        except ValueError:
            continue
        if target in network:
            end = entries[index + 1].start() if index + 1 < len(entries) else len(output)
            matches.append((network.prefixlen, output[entry.start():end]))
    longest = max((length for length, _ in matches), default=-1)
    return '\n'.join(block for length, block in matches if length == longest)


def parse_route_output(output: str, platform: str) -> list[tuple[str, str]]:
    paths = []
    if _is_huawei(platform):
        for line in output.splitlines():
            m = re.search(r'(\d+\.\d+\.\d+\.\d+/\d+)\s+(\w+)\s+\d+\s+\d+\s+\w*\s+(\S+)\s+(\S+)', line)
            if m:
                paths.append(("directly connected" if m.group(2).lower() == 'direct' else m.group(3).strip(), normalize_interface_name(m.group(4))))
            elif (m2 := re.search(r'^\s+(?:OSPF|Static|RIP|BGP|Direct|Comware|HP)\s+\d+\s+\d+\s+\w*\s+(\S+)\s+(\S+)', line, re.I)):
                paths.append((m2.group(1).strip(), normalize_interface_name(m2.group(2))))
            elif (m3 := re.search(r'^\s+(\d+\.\d+\.\d+\.\d+)\s+(\S+)\s*$', line)):
                paths.append((m3.group(1).strip(), normalize_interface_name(m3.group(2))))
    elif _is_juniper(platform):
        for line in output.splitlines():
            if (m := re.search(r'(?:to\s+(\S+)\s+via\s+(\S+)|via\s+(\S+))', line)):
                nh, intf = (m.group(1), m.group(2)) if (m.group(1) and m.group(2)) else ("directly connected", m.group(3))
                paths.append((nh.strip(), normalize_interface_name(intf)))
    else:
        descriptors = False
        for raw in output.splitlines():
            line = raw.strip()
            if _IOS_ENTRY.match(line):
                descriptors = False
                continue
            if line.lower().startswith('routing descriptor blocks'):
                descriptors = True
                continue
            if descriptors or line.startswith('*'):
                # The first address is the next hop. A following "from" is the
                # route advertiser, and recursive static routes can omit "via".
                match = re.match(r'^\*?\s*([\d.]+)(?:\s*,(.*))?$', line)
                if match:
                    try:
                        nh = str(ipaddress.IPv4Address(match[1]))
                    except ValueError:
                        continue
                    via = re.search(r'\bvia\s+([^,\s]+)', match[2] or '', re.I)
                    paths.append((nh, normalize_interface_name(via[1]) if via else ''))
                    continue
            if not line or any(h in line.lower() for h in ("routing entry for", "known via", "routing descriptor blocks", "is subnetted")):
                continue
            if 'directly connected' in line:
                m_if = re.search(r'via\s+(\S+)', line)
                parts = [p.strip() for p in line.split(',')]
                intf = normalize_interface_name(m_if.group(1)) if m_if else (normalize_interface_name(parts[-1]) if len(parts) > 1 and parts[-1] and parts[-1][0].isalpha() else "")
                paths.append(("directly connected", intf))
            elif 'via' in line:
                pre, post = (s.strip() for s in line.split('via', 1))
                m_ip = re.search(r'^(?:\*\s*)?([\d\.]+)', pre)
                if m_ip and ',' in pre:
                    m_if = re.match(r'^(\S+)', post)
                    paths.append((m_ip.group(1), normalize_interface_name(m_if.group(1)) if m_if else ""))
                else:
                    parts = [p.strip() for p in post.split(',')]
                    if parts:
                        intf = normalize_interface_name(parts[-1]) if len(parts) > 1 and parts[-1] and parts[-1][0].isalpha() else ""
                        paths.append((parts[0], intf))
    return list(dict.fromkeys(paths))

def _discard_route(nh, interface):
    return any(re.fullmatch(r'(?:null\s*0|discard|reject|blackhole|black-hole|drop)', str(v).strip(), re.I)
               for v in (nh, interface))


def _route_flag_disabled(value):
    if isinstance(value, str):
        return value.strip().casefold() in {'0', 'false', 'off', 'no', 'inactive', 'disabled', 'unselected'}
    return value == 0


def _route_choices(records, target_ip, vrf):
    """Compare only routes in the requested table. Missing costs are not zero."""
    from services.ip_locator_trace_service import _route_row

    def number(record, *keys):
        for key in keys:
            value = str(record.get(key, '')).strip()
            if value.isdecimal() and len(value) <= 12:
                return int(value)
        return None

    address = ipaddress.ip_address(target_ip)
    candidates = []
    for record in records:
        if _route_flag_disabled(record.get('active')) or _route_flag_disabled(record.get('selected')):
            continue
        row = _route_row(record, device_id='', vrf=vrf or 'default')
        if not row or row['vrf_name'] != (vrf or 'default'):
            continue
        network = ipaddress.ip_network(row['destination'], strict=False)
        if address not in network:
            continue
        row.update(length=network.prefixlen, preference=number(record, 'preference', 'distance', 'admin_distance'),
                   metric=number(record, 'metric', 'cost'),
                   next_vrf=str(record.get('next_hop_vrf') or record.get('nexthop_vrf') or row['vrf_name']).strip())
        candidates.append(row)
    if not candidates:
        return []
    longest = max(r['length'] for r in candidates)
    candidates = [r for r in candidates if r['length'] == longest]
    for key in ('preference', 'metric'):
        if key == 'metric' and len({r['protocol'] for r in candidates}) != 1:
            break
        values = {r[key] for r in candidates}
        if None in values:
            if len(values) > 1 or len({r['protocol'] for r in candidates}) > 1:
                break
            continue
        best = min(values)
        candidates = [r for r in candidates if r[key] == best]
    paths = []
    for row in candidates:
        nh, iface = row['next_hop'], row['interface']
        if _discard_route(nh, iface) or _discard_route(row['protocol'], ''):
            nh = 'discard'
        elif row['protocol'] in ('direct', 'connected', 'local', 'c', 'l'):
            nh = 'directly connected'
        elif not nh or nh in ('0.0.0.0', '::'):
            nh = 'unresolved'
        paths.append((nh, normalize_interface_name(iface), row['next_vrf']))
    return list(dict.fromkeys(paths))


def _target_routes(records, target_ip, vrf):
    return [(nh, iface) for nh, iface, _ in _route_choices(records, target_ip, vrf)]


def _cli_choices(output, platform, target_ip, vrf):
    from services.ip_locator_route_parsers import parse_routing_table
    if not _is_huawei(platform) and not _is_juniper(platform):
        output = _ios_target_block(output, target_ip)
    records = parse_routing_table(output, platform)
    if records:
        # IOS table parsers may omit the [distance/metric] pair.
        by_address = {}
        for line in output.splitlines():
            match = re.search(r'\[(\d+)/(\d+)\]\s+via\s+([\d.]+)', line)
            if match:
                by_address.setdefault(match[3], []).append((match[1], match[2]))
        for row in reversed(records):
            ranks = by_address.get(row.get('next_hop'))
            if ranks:
                row['preference'], row['metric'] = ranks.pop()
        return _route_choices(records, target_ip, vrf)
    paths = parse_route_output(output, platform)
    if not paths and re.search(r'^\s*(?:\*\s*)?(?:(?:via|next hop:|routing via)\s+)?(?:Null0|discard|reject|blackhole)\s*$', output, re.I | re.M):
        return [('discard', '', vrf)]
    return [('discard' if _discard_route(nh, iface) else nh, iface, vrf) for nh, iface in paths]


def _route_symmetry(forward, reverse, src, dst):
    """Compare complete device chains only, never infer packet-level symmetry."""
    def chain(hops, start, end):
        if any(h.get('is_ecmp') or len(h.get('candidate_next_hops', [])) > 1 for h in hops):
            return None
        ids = [str(h['device_id']) for h in hops if h.get('device_id')]
        return ids if ids and ids[0] == str(start) and ids[-1] == str(end) else None

    a, b = chain(forward, src, dst), chain(reverse, dst, src)
    if not a or not b:
        return 'unknown'
    return 'symmetric' if a == b[::-1] else 'asymmetric'


def _arp_mac(output, target_ip):
    for line in output.splitlines():
        if target_ip in line.split() and (match := _MAC_RE.search(line)):
            return match.group(1)
    return ''


def parse_neighbors_output(output: str, local_intf: str, platform: str) -> str:
    norm_local = normalize_interface_name(local_intf).lower()
    if not norm_local:
        return ""
    if _is_huawei(platform):
        for block in re.split(r'-{20,}|(?=LLDP neighbor-information of port|LLDP neighbor-information of)', output):
            if not block.strip():
                continue
            m = re.search(r'(?:Local\s+Int(?:f|erface)\s*[:\-]\s*(.+?)$|of port\s+(\S+?)(?:\s*:|\[))', block, re.I | re.M)
            if not m:
                continue
            parsed = m.group(1) or m.group(2) or ""
            if '[' in parsed and ']' in parsed:
                parsed = parsed.split('[')[1].split(']')[0]
            if normalize_interface_name(parsed.strip(':').strip()).lower() == norm_local:
                sm = re.search(r'(?:System\s*Name|SysName)\s*[:\-]\s*(.+?)$', block, re.I | re.M)
                if sm:
                    return sm.group(1).strip().split('.')[0]
        return ""
    if _is_juniper(platform):
        for raw in output.splitlines():
            line = raw.strip()
            parts = line.split()
            if len(parts) >= 2 and not line.startswith(('Local Interface', '---', 'Parent Interface')) and normalize_interface_name(parts[0]).lower() == norm_local:
                return parts[-1].split('.')[0]
        return ""
    for raw in output.splitlines():
        line = raw.strip()
        parts = line.split()
        if len(parts) < 2 or line.startswith(('Device ID', 'Capability', 'System Name', 'Local Intf')):
            continue
        for i in range(1, len(parts)):
            if normalize_interface_name("".join(parts[1:i + 1])).lower() == norm_local:
                return parts[0].split('.')[0]
    return ""

def _first_regex_int(text: str, patterns: tuple[tuple[str, int, int], ...]) -> int | None:
    for pat, flags, grp in patterns:
        if (m := re.search(pat, text, flags)):
            return int(m.group(grp))
    return None

def parse_interface_counters(output: str, platform: str) -> dict:
    in_err = _first_regex_int(output, ((r'Input errors:\s*Errors:\s*(\d+)', re.I, 1), (r'(\d+)[^\S\r\n]+(?:input errors|errors\b)', re.I, 1), (r'Input errors:\s*(\d+)', re.I, 1))) or 0
    if in_err == 0:
        in_err = _first_regex_int(output, ((r'Input:\s*\d+\s+packets,\s*\d+\s+bytes,\s*\d+\s+buffers,\s*(\d+)\s+errors', re.I, 1),)) or 0
    crc = _first_regex_int(output, ((r'(\d+)[^\S\r\n]+CRC', re.I, 1),)) or 0
    in_drops = _first_regex_int(output, ((r'Input queue:.*?(\d+)/(\d+)/(\d+)/(\d+)\s*\(size/max/drops/flushes\)', 0, 3), (r'Input errors:.*?\bDrops:\s*(\d+)', re.S | re.I, 1), (r'Input drops:\s*(\d+)', re.I, 1))) or 0
    out_drops = _first_regex_int(output, ((r'Total output drops:\s*(\d+)', re.I, 1), (r'Output errors:.*?\bDrops:\s*(\d+)', re.S | re.I, 1)))
    if out_drops is None and (om := re.search(r'\bOutput:\s*(.*)', output, re.S | re.I)):
        out_drops = _first_regex_int(om.group(1), ((r'(\d+)[^\S\r\n]+discarded', re.I, 1), (r'discarded:\s*(\d+)', re.I, 1)))
    if out_drops is None:
        out_drops = _first_regex_int(output, ((r'Output drops:\s*(\d+)', re.I, 1), (r'(\d+)[^\S\r\n]+discarded', re.I, 1), (r'discarded:\s*(\d+)', re.I, 1))) or 0
    return {"input_errors": in_err, "crc": crc, "input_drops": in_drops, "output_drops": out_drops}

def parse_cpu_utilization(output: str) -> int:
    return _first_regex_int(output, ((r'CPU utilization for five seconds:\s*(\d+)\%', 0, 1), (r'CPU [Uu]sage\s*:\s*(\d+)\%', 0, 1))) or 0

def get_device_vrf_for_ip(conn, device_id: str, ip: str) -> str:
    try:
        row = conn.execute("SELECT vrf_id FROM ip_addresses WHERE device_id = ? AND address = ?", (device_id, ip.strip())).fetchone()
        if row and row['vrf_id']:
            vr = conn.execute("SELECT vrf_name FROM vrfs WHERE id = ?", (row['vrf_id'],)).fetchone()
            if vr:
                return vr['vrf_name']
    except Exception:
        pass
    return 'default'

def match_route_offline(device_id: str, target_ip: str, vrf_name: str = 'default', conn=None) -> list[dict]:
    try:
        ip_obj = ipaddress.ip_address(target_ip.strip())
    except Exception:
        return []
    owns = conn is None
    if owns:
        conn = get_db_connection()
    def lookup(vrf: str) -> list[dict]:
        matched = []
        for row in conn.execute("SELECT destination, next_hop, protocol, outgoing_interface, metric, vrf_name FROM route_table WHERE device_id = ? AND vrf_name = ?", (device_id, vrf)).fetchall():
            dest = row['destination'].strip()
            try:
                net = ipaddress.ip_network(dest, strict=False)
                if ip_obj in net:
                    prefix, mask_str = dest.split('/')
                    ml = int(mask_str)
                    mi = (0xffffffff >> (32 - ml)) << (32 - ml)
                    matched.append({
                        'prefix': prefix, 'mask': f"{(mi >> 24) & 0xff}.{(mi >> 16) & 0xff}.{(mi >> 8) & 0xff}.{mi & 0xff}",
                        'prefix_len': net.prefixlen, 'next_hop': row['next_hop'], 'protocol': row['protocol'],
                        'interface': row['outgoing_interface'], 'metric': row['metric'], 'vrf_name': row['vrf_name'],
                    })
            except Exception:
                continue
        return matched
    try:
        res = lookup(vrf_name) or (lookup('default') if vrf_name != 'default' else [])
        if not res:
            return []
        max_len = max(r['prefix_len'] for r in res)
        return [r for r in res if r['prefix_len'] == max_len]
    finally:
        if owns:
            conn.close()

async def trace_route_path_async(conn, start_device_id: str, target_ip: str, vrf: str = None, *, scope: DiagnosisScope, source_ip: str = '', protocol: str = '', port: int = 0) -> tuple[list[dict], str, str, dict]:
    last_log = ""
    diag_context = {
        "cef_verified": None, "cef_logs": "", "bgp_verified": None, "bgp_logs": "",
        "ha_verified": None, "ha_logs": "", "perf_logs": "", "perf_warning": None, "perf_details": [],
        "route_sources": [], "vrf_logs": "", "acl_logs": "", "acl_verified": None, "acl_evidence": [],
        "endpoint_state": {}, "force_live_route": True, "route_cache_hits": 0, "command_cache_hits": 0,
        "live_commands": [], "path_interface_states": [],
    }
    device_cache: dict[str, dict] = {}
    async def load_trace_device(device_id: str):
        scope.check(device_id)
        key = str(device_id)
        if key not in device_cache:
            device_cache[key] = await asyncio.to_thread(_load_device, key)
        return device_cache[key]

    def merge_hops(branches):
        merged = []
        for index in range(max(map(len, branches), default=0)):
            paths = [branch[index] for branch in branches if len(branch) > index]
            first = paths[0]
            if all(p == first for p in paths):
                merged.append(first)
                continue
            merged.append({
                'hop': first['hop'], 'device_id': None, 'device_type': 'router',
                'ip': ' | '.join(str(p.get('ip') or '') for p in paths),
                'device_name': ' | '.join(str(p.get('device_name') or '') for p in paths),
                'status': 'active' if all(p['status'] == 'active' for p in paths) else 'warning',
                'detail': 'ECMP', 'is_ecmp': True, 'paths': paths,
            })
        return merged

    async def resolve_branches(hop_count: int, visited_ids: set, current_hop: dict, branch_specs: list[tuple[str, str]]) -> tuple[list[dict], str]:
        results = []
        for nh, next_vrf in branch_specs:
            if scope.remaining <= 0:
                diag_context['budget_exhausted'] = True
                break
            nd = await asyncio.to_thread(scope.neighbor, nh, None, next_vrf)
            if not nd:
                results.append(([current_hop, {"hop": hop_count + 1, "ip": nh, "device_name": f"未确认下一跳 ({nh})", "device_id": None, "device_type": "unknown", "status": "warning", "detail": "无法在授权范围和指定 VRF 中确认下一跳", "vrf": next_vrf}], "unknown"))
            elif (nd['id'], next_vrf) in visited_ids:
                results.append(([current_hop, _dev_hop(nd, hop_count + 1, "blocked", "检测到路由环路 (Routing loop detected)")], "interrupted"))
            else:
                sub_hops, sub_conc = await trace_recursive(nd['id'], hop_count + 1, visited_ids, next_vrf)
                for sub in sub_hops:
                    sub.setdefault('vrf', next_vrf)
                results.append(([current_hop] + sub_hops, sub_conc))
        if not results:
            return [current_hop], "unknown"
        if len(results) == 1:
            return results[0]
        complete = all(c == "reachable" for _, c in results) and not diag_context.get('budget_exhausted')
        return merge_hops([path for path, _ in results]), "reachable" if complete else "unknown"
    async def trace_recursive(current_device_id: str, hop_count: int, visited_ids: set, current_vrf: str = 'default') -> tuple[list[dict], str]:
        nonlocal last_log
        if hop_count > 15:
            diag_context['budget_exhausted'] = True
            return [{"hop": hop_count, "ip": "*", "device_name": "超时节点", "device_type": "unknown", "status": "timeout", "detail": "超出最大诊断跳数 (TTL Exceeded)"}], "interrupted"
        if scope.remaining <= 0:
            diag_context['budget_exhausted'] = True
            return [], 'unknown'
        scope.remaining -= 1
        dev = await load_trace_device(current_device_id)
        if not dev:
            return [], "interrupted"
        dev_label = dev.get('hostname') or dev.get('ip_address')
        visited_ids = visited_ids | {(dev['id'], current_vrf)}
        platform = dev.get('platform') or 'cisco_ios'
        conn_params, client = _build_ssh_params(dev), None
        registry_routes = None

        async def run_cmd(command: str) -> str:
            nonlocal client, registry_routes
            dev_ip = dev.get('ip_address') or dev.get('hostname') or 'unknown'
            diag_context['live_commands'].append({'device_id': dev.get('id'), 'device_name': dev_label, 'command': command, 'collected_at': _beijing_now_iso(), 'source': 'live_cli', 'is_cached': False})
            if dev.get('platform_profile_id'):
                nc = str(command or '').lower()
                has_vrf = bool(current_vrf and current_vrf != 'default')
                action_code = next((
                    (f'{base}_vrf' if (has_vrf and vrf_ok) else base)
                    for tokens, base, vrf_ok in (
                        (('bgp',), 'get_bgp_neighbors', True), (('arp',), 'get_arp_table', True), (('mac',), 'get_mac_table', True),
                        (('route', 'routing-table'), 'get_route_table', True), (('lldp',), 'get_lldp_neighbors', False),
                        (('interface',), 'get_interface_brief', False), (('cpu',), 'get_cpu', False), (('memory',), 'get_memory', False),
                    ) if any(t in nc for t in tokens)
                ), None)
                if not action_code:
                    raise DeviceConnectionError('platform_registry:UNSUPPORTED_ACTION: diagnostic command is not a registered action')
                reg = await _execute_registry_diagnostic_action(dev, action_code, parameters={'vrf': current_vrf} if action_code.endswith('_vrf') else None, include_raw_output=True)
                if not reg or not reg.get('success'):
                    raise DeviceConnectionError(f"platform_registry:{(reg or {}).get('error_code') or 'ACTION_FAILED'}:{(reg or {}).get('error') or 'registered diagnostic action failed'}")
                if action_code in ('get_route_table', 'get_route_table_vrf'):
                    registry_routes = _route_choices(reg.get('records') or [], target_ip, current_vrf)
                return str(reg.get('raw_output') or '')
            if client is None:
                ssh_port = int(dev.get('port') or dev.get('management_port') or 22)
                from drivers.ssh_compat import is_ssh_port_open
                if not await asyncio.to_thread(is_ssh_port_open, dev_ip, ssh_port):
                    raise DeviceConnectionError(f"SSH port {ssh_port} is closed/unreachable")
                try:
                    client = await asyncio.to_thread(ConnectHandler, **conn_params)
                    if conn_params.get('secret'):
                        try:
                            await asyncio.to_thread(client.enable)
                        except Exception:
                            pass
                except Exception as conn_err:
                    raise DeviceConnectionError(str(conn_err))
            return await asyncio.to_thread(client.send_command, command, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=30)
        try:
            if hop_count == 1:
                cmd_vrf = _vendor_cmd('vrf', platform)
                try:
                    diag_context["vrf_logs"] += f"[{dev_label}]# {cmd_vrf}\n{await run_cmd(cmd_vrf)}\n"
                except Exception as e:
                    diag_context["vrf_logs"] += f"[{dev_label}]# {cmd_vrf}\nError: {e}\n"
            cmd_route = _vendor_cmd('route', platform, target_ip=target_ip, vrf=current_vrf)
            last_log += f"\n[{dev_label}]# {cmd_route}\n"
            try:
                route_output = await run_cmd(cmd_route)
                last_log += route_output + "\n" if registry_routes is None else f"{len(registry_routes)} matching route(s)\n"
            except Exception as e:
                last_log += f"Error executing route check: {e}\n"
                return [_dev_hop(dev, hop_count, 'warning', '设备路由查询失败')], 'unknown'
            choices = registry_routes if registry_routes is not None else _cli_choices(route_output, platform, target_ip, current_vrf)
            if any(not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', v) for _, _, v in choices):
                return [_dev_hop(dev, hop_count, "warning", "下一跳 VRF 无法确认")], "unknown"
            if choices and all(nh == 'discard' for nh, _, _ in choices):
                diag_context['discard_device'] = dev_label
                return [_dev_hop(dev, hop_count, 'blocked', '目标匹配丢弃路由 (Null0 / discard)', vrf=current_vrf)], 'interrupted'
            if len(choices) > 1:
                diag_context['multipath'] = True
            if any(nh in ('discard', 'unresolved') for nh, _, _ in choices):
                return [_dev_hop(dev, hop_count, 'warning', '候选路径含丢弃或未解析下一跳')], 'unknown'
            if len(choices) > 8:
                diag_context['budget_exhausted'] = True
                choices = choices[:8]
            unique_paths = [(nh, iface) for nh, iface, _ in choices]
            route_source = _route_source_from_text(route_output)
            diag_context["route_sources"].append({"device": dev_label, "source": route_source})
            cmd_cef = _vendor_cmd('cef', platform, target_ip=target_ip, vrf=current_vrf)
            if not cmd_cef:
                diag_context["cef_logs"] += f"[{dev_label}]# (CEF check skipped on Ruijie RGOS)\n"
            else:
                diag_context["cef_logs"] += f"[{dev_label}]# {cmd_cef}\n"
                try:
                    cef_out = await run_cmd(cmd_cef)
                    diag_context["cef_logs"] += cef_out + "\n"
                    cef_l = cef_out.lower()
                    if any(t in cef_l for t in ('no route', 'not found', 'drop', 'not in table')):
                        diag_context["cef_verified"] = False
                    elif cef_out.strip() and diag_context['cef_verified'] is not False and not any(token in cef_l for token in ('invalid input', 'unrecognized command', 'permission denied')):
                        diag_context["cef_verified"] = True
                except Exception as e:
                    diag_context["cef_logs"] += f"Error: {e}\n"
            if route_source == "BGP":
                cmd_bgp = _vendor_cmd('bgp', platform, target_ip=target_ip, vrf=current_vrf)
                diag_context["bgp_logs"] += f"[{dev_label}]# {cmd_bgp}\n"
                try:
                    bgp_out = await run_cmd(cmd_bgp)
                    diag_context["bgp_logs"] += bgp_out + "\n"
                    if any(t in bgp_out.lower() for t in ("not in table", "not active", "not found", "no such", "inactive")):
                        diag_context["bgp_verified"] = False
                    elif bgp_out.strip():
                        diag_context["bgp_verified"] = True
                except Exception as e:
                    diag_context["bgp_logs"] += f"Error: {e}\n"
            cmd_ha = _vendor_cmd('ha', platform)
            diag_context["ha_logs"] += f"[{dev_label}]# {cmd_ha}\n"
            try:
                ha_out = await run_cmd(cmd_ha)
                diag_context["ha_logs"] += ha_out + "\n"
                hl = ha_out.lower()
                # Multiple groups may legitimately elect the same master.
                if any(t in hl for t in ('master', 'backup', 'active', 'standby')):
                    diag_context["ha_observed"] = True
                    diag_context["ha_logs"] += "Group roles observed; peer consistency unverified.\n"
            except Exception as e:
                diag_context["ha_logs"] += f"Error: {e}\n"
            for _, egress_intf in unique_paths:
                if not egress_intf:
                    continue
                try:
                    counters = parse_interface_counters(await run_cmd(_vendor_cmd('intf', platform, intf=egress_intf)), platform)
                    cpu_val = parse_cpu_utilization(await run_cmd(_vendor_cmd('cpu', platform)))
                    await run_cmd(_vendor_cmd('mem', platform))
                    if diag_context["perf_warning"] is None:
                        diag_context["perf_warning"] = False
                    warn = counters["crc"] > 0 or counters["input_errors"] > 0 or cpu_val > 80
                    if warn:
                        diag_context["perf_warning"] = True
                    diag_context["perf_logs"] += (
                        f"[{dev_label}] Performance Telemetry Summary:\n  - Egress Interface: {egress_intf}\n"
                        f"  - Input Errors: {counters['input_errors']} | CRC Errors: {counters['crc']}\n"
                        f"  - Input Queue Drops: {counters['input_drops']} | Output Queue Drops: {counters['output_drops']}\n"
                        f"  - CPU Utilization: {cpu_val}%\n  - Status: {'WARNING' if warn else 'HEALTHY'}\n"
                    )
                    diag_context["perf_details"].append({"device": dev_label, "interface": egress_intf, "counters": counters, "cpu": cpu_val})
                except Exception as e:
                    diag_context["perf_logs"] += f"Error gathering perf: {e}\n"
                cmd_acl = _vendor_cmd('acl', platform, intf=egress_intf)
                diag_context["acl_logs"] += f"[{dev_label}]# {cmd_acl}\n"
                try:
                    acl_out = await run_cmd(cmd_acl)
                    diag_context["acl_logs"] += acl_out + "\n"
                    acl_ev = {**_classify_acl_evidence(acl_out, source_ip, target_ip, protocol, port, direction='egress'), 'device': dev_label, 'device_id': dev.get('id'), 'interface': egress_intf, 'command': cmd_acl}
                    diag_context["acl_evidence"].append(acl_ev)
                    if acl_ev['decision'] == 'deny':
                        diag_context["acl_verified"] = False
                    elif acl_ev['decision'] in {'permit', 'not_configured'} and diag_context["acl_verified"] is not False:
                        diag_context["acl_verified"] = True
                except Exception as e:
                    diag_context["acl_logs"] += f"Error: {e}\n"
            if not unique_paths:
                return [_dev_hop(dev, hop_count, "warning", "未取得可解析的目标路由")], "unknown"
            direct = [nh in ('directly connected', 'local') for nh, _ in unique_paths]
            if any(direct) and not all(direct):
                return [_dev_hop(dev, hop_count, 'warning', '直连与递归路由冲突')], 'unknown'
            if all(direct):
                is_local = current_vrf == 'default' and target_ip.strip() == (dev.get('ip_address') or '').strip()
                if not is_local:
                    owner = await asyncio.to_thread(scope.address, target_ip, current_vrf)
                    is_local = bool(owner and str(owner['id']) == str(dev['id']))
                if is_local:
                    return [_dev_hop(dev, hop_count, "active", "Reached target local interface"), _target_hop(hop_count + 1, target_ip, "active", "到达目标 (环回口/本地接口)")], "reachable"
                cmd_arp = _vendor_cmd('arp', platform, target_ip=target_ip, vrf=current_vrf)
                last_log += f"[{dev_label}]# {cmd_arp}\n"
                try:
                    arp_out = await run_cmd(cmd_arp)
                    last_log += arp_out + "\n"
                except Exception as e:
                    last_log += f"Error executing ARP check: {e}\n"
                    return [_dev_hop(dev, hop_count, 'warning', 'ARP 查询失败')], 'unknown'
                cur = _dev_hop(dev, hop_count, "active", "directly connected", interface_name=unique_paths[0][1] if unique_paths else "")
                mac = _arp_mac(arp_out, target_ip)
                if mac:
                    diag_context['arp_only'] = True
                    return [cur, _target_hop(hop_count + 1, target_ip, "warning", f"仅有 ARP 记录，未证明主机可达 (MAC: {mac})")], "unknown"
                return [cur, _target_hop(hop_count + 1, target_ip, "warning", "未取得目标 ARP")], "unknown"
            detail = "候选路径（实际流未确认）: " + ", ".join(f"{nh} via {i}" for nh, i in unique_paths) if len(unique_paths) > 1 else f"Next-hop: {unique_paths[0][0]} via {unique_paths[0][1]}"
            cur = _dev_hop(dev, hop_count, "active", detail, interface_name=unique_paths[0][1] if len(unique_paths) == 1 else "", egress_interfaces=[i for _, i in unique_paths])
            cur.update(vrf=current_vrf, candidate_next_hops=[
                {'ip': nh, 'interface': iface, 'vrf': table} for nh, iface, table in choices])
            if any(table != current_vrf for _, _, table in choices):
                diag_context['vrf_transition'] = True
            specs = [(nh, table) for nh, _, table in choices]
            if client is not None:
                await asyncio.to_thread(client.disconnect)
                client = None
            return await resolve_branches(hop_count, visited_ids, cur, specs)
        except DeviceConnectionError as conn_err:
            last_log += f"Connection failed to {dev_label}: {conn_err}\n"
            return [_dev_hop(dev, hop_count, 'warning', '管理面无法连接，转发状态未知')], 'unknown'
        finally:
            if client is not None:
                try:
                    await asyncio.to_thread(client.disconnect)
                except Exception:
                    pass
    hops, conclusion = await trace_recursive(start_device_id, 1, set(), vrf or 'default')
    if diag_context.get('budget_exhausted'):
        conclusion = 'unknown'
    for hop in hops:
        hop.setdefault('vrf', vrf or 'default')
    return hops, conclusion, last_log, diag_context

def _beijing_now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat(timespec='seconds')

def _new_diagnosis_run_id() -> str:
    return f"NPA-{datetime.now(_BEIJING_TZ).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"

def _snapshot_meta(run_id: str, source: str, collected_at: str | None = None, is_cached: bool = False, age_seconds: int = 0) -> dict:
    return {'run_id': run_id, 'source': source, 'collected_at': collected_at or _beijing_now_iso(), 'age_seconds': max(0, int(age_seconds or 0)), 'is_cached': bool(is_cached)}

async def _run_stabilized_probe(probe_args: dict, max_attempts: int = 3) -> tuple[dict, list[dict]]:
    attempts, last_result, delays = [], {'tests': {}}, (0, 2, 3)
    for idx in range(max(1, max_attempts)):
        if idx:
            await asyncio.sleep(delays[min(idx, len(delays) - 1)])
        ts = _beijing_now_iso()
        try:
            last_result = await run_probe_async(**probe_args)
        except Exception as exc:
            last_result = {'tests': {}, 'error': str(exc)}
        tests = last_result.get('tests', {})
        res = tests.get('ping', {}) if 'ping' in probe_args.get('tests', []) else ((tests.get('tcp') or [{}])[0])
        ok = bool(res.get('success'))
        attempts.append({
            'attempt': idx + 1, 'success': ok, 'loss_percent': res.get('loss_percent'),
            'latency_ms': res.get('rtt', {}).get('avg') if isinstance(res.get('rtt'), dict) else res.get('latency_ms'),
            'detail': res.get('detail') or ('Probe error' if last_result.get('error') else ''), 'collected_at': ts, 'source': 'live_probe', 'is_cached': False,
        })
        if ok:
            break
    return last_result, attempts

def _step(name: str, status: str, message: str, log: str, **extra) -> dict:
    return {"name": name, "status": status, "message": message, "log": log, **extra}

async def run_diagnose_async(source_ip: str, target_ip: str, port: int = 443, protocol: str = 'TCP', vrf: str = None, src_vrf: str = None, *, scope: DiagnosisScope) -> dict:
    if protocol not in ('TCP', 'ICMP'):
        raise ValueError('Unsupported diagnostic protocol')
    active_vrf = vrf or src_vrf
    run_id, started_at = _new_diagnosis_run_id(), _beijing_now_iso()
    steps: list[dict] = [
        _step(
            "P0. VRF 发现 (VRF Discovery)", "success",
            f"已使用用户指定 VRF 路由上下文: {active_vrf}" if active_vrf else "未指定 VRF 上下文，默认使用全局路由表 (Global Table)。",
            f"VRF Context Specified: {active_vrf}" if active_vrf else "No VRF context specified. Fallback to global table.",
        )
    ]
    origin, owner, target_managed_device, endpoint = await asyncio.to_thread(
        scope.resolve, source_ip, target_ip, active_vrf)
    source_dev_id = origin['id']
    scope.check(source_dev_id)
    src_dev_obj = await asyncio.to_thread(_load_device, source_dev_id)
    if not src_dev_obj:
        raise DiagnosisScopeError()
    source_kind = '受管源设备' if owner else '接入设备（仅作路径起点）'
    steps.append(_step("P1. 资产发现 (Asset Discovery)", "success" if owner else "warning",
                       f"{source_kind}：{origin['hostname']}", source_kind))
    paths = []
    reg = await _execute_registry_diagnostic_action(
        src_dev_obj, 'get_route_table_vrf' if active_vrf else 'get_route_table',
        parameters={'vrf': active_vrf} if active_vrf else None)
    if reg is not None:
        if reg.get('success'):
            paths = _target_routes(reg.get('records') or [], target_ip, active_vrf)
    else:
        platform = src_dev_obj.get('platform') or 'cisco_ios'
        cmd = _vendor_cmd('route', platform, target_ip=target_ip, vrf=active_vrf)
        try:
            output = await asyncio.to_thread(_send_command, src_dev_obj, cmd, True)
            paths = [(nh, iface) for nh, iface, _ in _cli_choices(output, platform, target_ip, active_vrf or 'default')]
        except Exception:
            logger.warning('NPA route classification failed', exc_info=True)
    is_direct_subnet = bool(paths) and all(nh in ('directly connected', 'local') for nh, _ in paths)
    steps.append(_step("P2. 目标分类 (Target Classification)", "success" if paths else "warning",
                       ('目标为直连网段' if is_direct_subnet else '目标为远程网段') if paths else '目标路由类型未知',
                       f"Matching routes: {len(paths)}"))
    arp_log, target_mac = "", ""
    if src_dev_obj:
        reg = await _execute_registry_diagnostic_action(src_dev_obj, 'get_arp_table_vrf' if active_vrf else 'get_arp_table', parameters={'vrf': active_vrf} if active_vrf else None)
        if reg is not None:
            recs = reg.get('records') or [] if reg.get('success') else []
            for rec in recs:
                if str(rec.get('ip') or rec.get('ip_address') or '').strip() == target_ip:
                    target_mac = str(rec.get('mac') or rec.get('mac_address') or '').strip()
                    break
            arp_log = f"[{src_dev_obj.get('hostname')}] registry get_arp_table returned {len(recs)} normalized record(s)\n"
        else:
            cmd = _vendor_cmd('arp', src_dev_obj.get('platform') or 'cisco_ios', target_ip=target_ip, vrf=active_vrf)
            try:
                arp_out = await asyncio.to_thread(_send_command, src_dev_obj, cmd, True)
                arp_log += f"[{src_dev_obj.get('hostname')}]# {cmd}\n{arp_out}\n"
                target_mac = _arp_mac(arp_out, target_ip)
            except Exception as e:
                arp_log += f"Error executing ARP check: {e}\n"
    if target_mac:
        mac_show = target_mac
        steps.append(_step("P3. ARP 分析 (ARP Analysis)", "success", f"ARP 分析成功：在网关上获取到 IP 对应的 MAC 绑定 ({mac_show})。", arp_log or f"ARP Cache entry found in database: MAC={mac_show}"))
    else:
        arp_msg = "ARP 缺失：直连网段未获取到目标 MAC，目标可能静默或离线。" if is_direct_subnet else "ARP 未发现：目标属于远程网段，源设备未持有目标主机 ARP；该结果仅作辅助证据，不判定二层正常或异常。"
        steps.append(_step("P3. ARP 分析 (ARP Analysis)", "warning", arp_msg, arp_log or "No ARP cache entry found in database or real-time query.", snapshot=_snapshot_meta(run_id, 'live_cli', _beijing_now_iso())))
    mac_norm = re.sub(r'[.:\-]', '', target_mac).lower() if target_mac else ""
    mac_log = ""
    if mac_norm and src_dev_obj and (src_dev_obj.get('role') or '').lower() in ('switch', 'access', 'distribution', 'core', 'l2', 'l3switch'):
        reg = await _execute_registry_diagnostic_action(src_dev_obj, 'get_mac_table_vrf' if active_vrf else 'get_mac_table', parameters={'vrf': active_vrf} if active_vrf else None)
        if reg is not None:
            recs = reg.get('records') or [] if reg.get('success') else []
            matched = [r for r in recs if re.sub(r'[.:\-]', '', str(r.get('mac') or r.get('mac_address') or '')).lower() == mac_norm]
            if matched:
                mac_log = f"[{src_dev_obj.get('hostname')}] registry get_mac_table matched {len(matched)} normalized record(s)\n"
        else:
            cmd = f"show mac address-table address {target_mac}"
            try:
                mac_log += f"[{src_dev_obj.get('hostname')}]# {cmd}\n{await asyncio.to_thread(_send_command, src_dev_obj, cmd, True)}\n"
            except Exception as e:
                mac_log += f"MAC Check Error: {e}\n"
    steps.append(_step(
        "P4. MAC 定位 (MAC Analysis)", "success" if mac_log else "warning",
        "MAC 定位查询已执行，结果需结合实时接口状态确认。" if mac_log else "未定位到目标主机的二层物理交换机端口，不能据此判定二层链路正常。",
        mac_log or "No switch port tracking needed for remote subnet route hops.", snapshot=_snapshot_meta(run_id, 'live_cli' if mac_log else 'derived'),
    ))
    steps.append(_step("P4.5. 实时接口链路验证 (Live Interface Validation)", "pending", "正在实时核验路径出接口及目标接入接口状态...", ""))
    # The two directions have independent route evidence, but share scope and budget.
    async def direction(device_id, src, dst):
        try:
            return await trace_route_path_async(None, device_id, dst, active_vrf, scope=scope,
                                                source_ip=src, protocol=protocol, port=port)
        except DiagnosisScopeError:
            raise
        except Exception:
            logger.exception('NPA route trace failed')
            return None

    directions = [asyncio.create_task(direction(source_dev_id, source_ip, target_ip))]
    if target_managed_device and str(target_managed_device['id']) != str(source_dev_id):
        directions.append(asyncio.create_task(direction(target_managed_device['id'], target_ip, source_ip)))
    try:
        traces = await asyncio.gather(*directions)
    finally:
        for task in directions:
            if not task.done():
                task.cancel()
        await asyncio.gather(*directions, return_exceptions=True)
    trace_success = traces[0] is not None
    hops, trace_conclusion, trace_log, diag_context = traces[0] or ([], 'unknown', '', {})
    reverse_context = {}
    return_hops, return_trace_log, return_trace_conclusion = [], '', 'unknown'
    if len(traces) == 2 and traces[1] is not None:
        return_hops, return_trace_conclusion, return_trace_log, reverse_context = traces[1]
        return_path_status, return_path_reason = 'collected', '已执行独立的回程路由递归。'
    elif len(traces) == 2:
        return_path_status, return_path_reason = 'failed', '回程设备侧路由递归失败。'
    elif target_managed_device:
        return_path_status, return_path_reason = 'same_device', '源与目标映射到同一设备。'
    else:
        return_path_status, return_path_reason = 'unavailable', '目标未映射到可查询的受管设备。'
    hops, return_hops = _annotate_hop_interfaces(hops), _annotate_hop_interfaces(return_hops)
    multipath = bool(diag_context.get('multipath') or reverse_context.get('multipath'))
    transition = bool(diag_context.get('vrf_transition') or reverse_context.get('vrf_transition'))
    symmetry = 'unknown'
    if (not multipath and not transition and target_managed_device
            and trace_conclusion == return_trace_conclusion == 'reachable'):
        symmetry = _route_symmetry(hops, return_hops, source_dev_id, target_managed_device['id'])
        if symmetry == 'asymmetric':
            return_path_reason = '正反向设备序列不同，存在非对称路由；不代表业务中断。'
        elif symmetry == 'symmetric':
            return_path_reason = '正反向路由设备序列相互对应。'
    if trace_success and trace_conclusion == "reachable":
        p5_step = _step("P5. 路由递归 (Route Recursion)", "success", f"控制面递归完成，共 {len(hops)} 条记录，不能单独证明业务可达。", trace_log)
    elif trace_success:
        reason_str = f"路径停止在第 {hops[-1]['hop']} 跳: {hops[-1]['device_name']} ({hops[-1]['detail']})" if hops else "中间中继节点断开"
        p5_step = _step("P5. 路由递归 (Route Recursion)", "warning", f"控制面路径未确认：{reason_str}。", trace_log)
    else:
        p5_step = _step("P5. 路由递归 (Route Recursion)", "warning", "未能完成指定路由表的设备侧递归，路径未知。", "Recursive routing trace skipped / failed.")
    steps.append(p5_step)
    endpoint_state = {}
    if endpoint:
        scope.check(endpoint['id'])
        endpoint_state = {'device_id': endpoint['id'], 'device_name': endpoint['hostname'],
                          'interface_name': endpoint['switch_port'], 'state': 'unknown'}
    path_if_ev = await _validate_path_interfaces(hops, endpoint_state, scope=scope)
    if endpoint:
        endpoint_state = next((item for item in path_if_ev['records']
                               if item.get('kind') == 'target_access'), endpoint_state)
    diag_context['endpoint_state'], diag_context['path_interface_states'] = endpoint_state, path_if_ev.get('records', [])
    if_down, if_deg, if_unk = path_if_ev.get('down', []), path_if_ev.get('degraded', []), path_if_ev.get('unknown', [])
    for item in if_down:
        mh = next((h for h in hops if str(h.get('device_id') or '') == str(item.get('device_id') or '') and normalize_interface_name(h.get('interface_name')).lower() == normalize_interface_name(item.get('interface_name')).lower()), None)
        if mh:
            mh.update({'status': 'blocked', 'detail': f"实时接口验证失败：{item.get('device_name')} {item.get('interface_name')} 当前 DOWN"})
    p45_lines = [f"[{i.get('device_name')}] {i.get('interface_name')} admin={i.get('admin_status', 'unknown')} oper={i.get('oper_status', 'unknown')} health={i.get('health', i.get('state', 'unknown'))} source={i.get('source', 'unknown')} collected_at={i.get('collected_at', '')}" for i in path_if_ev.get('records', [])]
    p45_st, p45_msg = (
        ('failed', f"实时接口验证失败：发现 {len(if_down)} 个接口 DOWN，已覆盖历史拓扑/路由可达结论。") if if_down else
        ('warning', f"实时接口验证不完整：{len(if_unk)} 个接口无法确认当前状态。") if if_unk else
        ('warning', f"实时接口验证完成：接口 UP，但发现 {len(if_deg)} 个接口存在错误计数或异常标志。") if if_deg else
        ('success', "实时接口验证完成：路径出接口和目标接入接口状态均已实时确认。") if path_if_ev.get('records') else
        ('warning', "未找到可验证的路径接口，不能把历史拓扑状态当作实时链路结论。")
    )
    steps[5].update({'status': p45_st, 'message': p45_msg, 'log': '\n'.join(p45_lines) or 'No live path interface evidence collected.', 'evidence': path_if_ev})
    cef_ok, acl_ok, bgp_ok, ha_ok = diag_context.get("cef_verified"), diag_context.get("acl_verified"), diag_context.get("bgp_verified"), diag_context.get("ha_verified")
    tri = lambda ok, s, f, u: ("success", s) if ok is True else (("failed", f) if ok is False else ("warning", u))
    steps.append(_step("P5.5. FIB 验证 (FIB Verification)", *tri(cef_ok, "FIB 转发面校验成功：已采集的控制面路由与转发面条目一致。", "FIB 转发故障：检测到软硬件路由表项失配或硬件转发面缺失该路由。", "FIB 转发面状态未知：未采集到足够的实时 CEF/FIB 证据，不能默认判定正常。"), diag_context.get("cef_logs") or "No CEF/FIB evidence collected."))
    steps.append(_step("P6. 策略分析 (Policy Analysis)", *tri(acl_ok, "安全策略校验完成：已采集的出方向证据未发现阻断当前五元组的规则。", "安全策略阻断：实时证据中发现与当前五元组相关的显式拒绝规则。", "安全策略状态未知：策略未采集、命令失败或仅发现绑定关系但尚未完成规则级五元组模拟。"), diag_context.get("acl_logs") or "No ACL attachment evidence collected.", evidence=diag_context.get("acl_evidence") or []))
    is_bgp = any(r.get("source") == "BGP" for r in diag_context.get("route_sources", []))
    steps.append(_step("P6.5. BGP 分析 (BGP Analysis)", *(tri(bgp_ok, "BGP 控制平面分析完成：已采集证据显示路由在边界自治系统正常安装。", "BGP 路由异常：检测到路由未激活、未安装或被策略过滤。", "BGP 状态未知：未采集到足够的实时 BGP 路由证据。") if is_bgp else ("success", "目标网段不是 BGP 路由，跳过 BGP 控制策略校验。")), (diag_context.get("bgp_logs") or "No BGP evidence collected.") if is_bgp else "Route source is OSPF/Static. BGP verification skipped."))
    steps.append(_step("P7. Overlay 分析 (Overlay Analysis)", "warning", "Overlay 状态未知：本次路径采集未包含足以排除 VXLAN/IPsec/GRE 封装的实时隧道证据。", "Overlay/tunnel evidence was not collected; absence of evidence is not treated as native forwarding."))
    steps.append(_step("P7.5. HA 分析 (HA Analysis)", *tri(ha_ok, "HA 状态校验完成：已采集证据显示网关冗余角色正常。", "HA 状态异常：检测到双 Master 脑裂或冗余组异常。", "HA 状态未知：未采集到足够的实时冗余协议证据。"), diag_context.get("ha_logs") or "No HA evidence collected."))
    proto_up = protocol.upper()
    source_capable = bool(owner and proto_up == 'ICMP' and active_vrf in (None, '', 'default'))
    probe_origin = 'device' if source_capable else 'server' if proto_up == 'TCP' else 'unavailable'
    attempts, observed, probe_error = [], None, ''
    if probe_origin == 'unavailable':
        probe_error = '无法从指定源地址或 VRF 发起 ICMP；未使用平台探测替代。'
    else:
        args = ({'target': target_ip, 'tests': ['ping'], 'source_device_id': source_dev_id,
                 'source_interface': source_ip} if source_capable else
                {'target': target_ip, 'tests': ['tcp'], 'tcp_ports': [port]})
        probe, attempts = await _run_stabilized_probe(args)
        tests = probe.get('tests', {})
        observed = tests.get('ping') if source_capable else (tests.get('tcp') or [None])[0]
        if not observed or probe.get('error') or tests.get('error') or observed.get('error'):
            probe_error = '探测器执行失败，未取得有效响应证据。'
        for attempt in attempts:
            attempt['origin'] = probe_origin
    probe_ok = bool(not probe_error and observed and observed.get('success'))
    has_success = source_capable and probe_ok
    final_latency = (observed.get('rtt') or {}).get('avg') if has_success else None
    probe_label = '指定源设备 ICMP' if source_capable else '平台侧 TCP（仅作参考）'
    probe_message = probe_error or f"{probe_label} 探测{'成功' if probe_ok else '未成功'}"
    steps.append(_step(
        f"P8. {protocol} 验证 ({protocol} Validation)",
        'success' if has_success else 'warning' if probe_error or not source_capable else 'failed',
        probe_message, json.dumps(attempts, ensure_ascii=False), probe_origin=probe_origin,
        probe_attempts=attempts, snapshot=_snapshot_meta(run_id, probe_origin),
    ))
    if endpoint_state.get('state') == 'down':
        hops = _mark_endpoint_down(hops, target_ip, endpoint_state)
    pw = diag_context.get("perf_warning")
    steps.append(_step(
        "P8.5. 性能分析 (Performance Analysis)",
        'success' if pw is False else 'warning',
        "端口性能校验警告：路径接口存在错包、丢包或 CPU 过载。" if pw is True else ("性能校验完成：已采集接口计数器和 CPU 证据，未发现设定阈值异常。" if pw is False else "性能状态未知：未采集到完整的实时接口计数器或设备负载证据。"),
        diag_context.get("perf_logs") or "No live performance evidence collected.",
    ))
    ev_quality = _derive_evidence_quality(diag_context, path_if_ev, return_path_status=return_path_status)
    ev_gaps = ev_quality['gaps']
    if multipath:
        ev_gaps.append('存在多条候选路径，未取得该业务流的实际转发选择')
    if transition:
        ev_gaps.append('跨 VRF 转发，回程起始路由表需独立核实')
    if reverse_context.get('budget_exhausted'):
        ev_gaps.append('回程路径超出查询预算')
    if not has_success:
        ev_gaps.append(probe_message if source_capable or probe_error else '平台侧 TCP 不能证明指定源地址到目标的连通性')
    if trace_conclusion != 'reachable':
        ev_gaps.append('正向控制面路径未确认')
    if diag_context.get('budget_exhausted'):
        ev_gaps.append('分支诊断达到查询上限')
    if return_path_status == 'collected' and return_trace_conclusion != 'reachable':
        ev_gaps.append('回程路由未确认可达')
    if ev_gaps:
        ev_quality.update(status='unknown', confidence_cap=70)
    endpoint_down = endpoint_state.get("state") == "down"
    p3_missing, p4_missing = steps[3].get('status') == 'warning', steps[4].get('status') == 'warning'
    p3_ev = "P3 ARP：缺失/未知（不作为当前二层正常结论）" if p3_missing else "P3 ARP：已获取或对远程目标不适用"
    p4_ev = "P4 MAC：未完成精确定位" if p4_missing else "P4 MAC：已执行定位或对远程目标不适用"
    confidence = "95%"
    evidence = [p3_ev, p4_ev, f"P5 路由递归：{trace_conclusion}", return_path_reason, probe_message]
    if endpoint_down or if_down:
        evidence.append("P4.5 实时采集发现接口 DOWN，需核对实际转发路径")
    ev_conflicts: list[str] = []
    if has_success and return_path_status == 'collected' and return_trace_conclusion == 'interrupted':
        ev_conflicts.append('源端探测成功，但回程路径递归发现阻断线索。')
    if has_success and (acl_ok is False or cef_ok is False):
        ev_conflicts.append('源端探测成功，但转发面或策略证据显示异常。')
    if has_success and (endpoint_down or if_down):
        ev_conflicts.append('P8 当前实时探测成功，但 P4.5 实时接口状态发现 DOWN；需要核对目标 IP 到接口的绑定关系。')
    if has_success and trace_conclusion == 'interrupted':
        ev_conflicts.append('P8 当前实时探测成功，但 P5 路径递归未得出可达结论；不能把任一历史结果单独作为根因。')
    if has_success and is_direct_subnet and p3_missing:
        ev_conflicts.append('直连网段的 P3 ARP 未发现目标，但 P8 当前实时探测成功；ARP 采集或目标接口定位需要复核。')
    finished_at = _beijing_now_iso()
    if ev_conflicts:
        confidence = '40%'
        evidence = ev_conflicts + [probe_message, f'P3 ARP：{"缺失/未知" if p3_missing else "已获取或不适用"}', f'P4 MAC：{"未完成" if p4_missing else "已执行或不适用"}', 'P4.5 已执行实时接口复核，冲突状态要求重新刷新关键节点后再确认。']
        steps.append(_step("P9. AI 根因推导 (AI Root Cause Engine)", "warning", "证据一致性检查发现冲突：已降低置信度，禁止生成确定性根因。", '[Evidence Conflict]\n' + '\n'.join(evidence), evidence_conflicts=ev_conflicts))
    elif ev_gaps:
        confidence = f"{min(int(confidence.rstrip('%') or 0), ev_quality['confidence_cap'])}%"
        evidence = evidence + [f"证据缺口：{g}" for g in ev_gaps]
        steps.append(_step("P9. AI 根因推导 (AI Root Cause Engine)", "warning", f"根因推导仅形成候选结论：证据不完整，置信度上限为 {confidence}。", '[Incomplete Evidence]\n' + '\n'.join(f'- {g}' for g in ev_gaps) + f'\nConfidence cap: {confidence}', evidence_gaps=ev_gaps))
    else:
        steps.append(_step("P9. AI 根因推导 (AI Root Cause Engine)", "success", f"AI 根因推导完成：判定置信度为 {confidence}。推导证据链已生成。", "[AI Engine] Analyzing Telemetry...\nEvidence Checklist:\n" + "\n".join(f"- {e}" for e in evidence) + f"\nConfidence: {confidence}"))
    steps.append(_step(
        "P9.5. 证据一致性检查 (Evidence Consistency)", 'warning' if (ev_conflicts or ev_gaps) else 'success',
        '存在证据冲突，已阻止高置信度根因输出。' if ev_conflicts else ('证据链不完整，未知项已显式列出并限制置信度。' if ev_gaps else '证据一致性检查通过：本次诊断结果使用同一运行快照。'),
        '\n'.join(ev_conflicts) if ev_conflicts else ('\n'.join(ev_gaps) if ev_gaps else 'No evidence conflicts or gaps detected.'),
        evidence_conflicts=ev_conflicts, evidence_gaps=ev_gaps, snapshot=_snapshot_meta(run_id, 'derived', finished_at),
    ))
    steps.append(_step("P10. 智能报告 (Smart Report)", "success", "智能诊断报告已成功生成。", "Smart NPA Report formatted."))
    for st in steps:
        st.setdefault('snapshot', _snapshot_meta(run_id, 'derived', finished_at, is_cached=False))
        st.setdefault('run_id', run_id)
    diagnostic_status = 'evidence_conflict' if ev_conflicts else ('incomplete_evidence' if ev_gaps else 'confirmed')
    conclusion, interrupted_at, repair_commands = 'unknown', '', ''
    impact = '尚不能确认指定业务路径的连通性'
    suggestion = '请补齐源端探测、接口及回程证据后复核，不据此直接修改配置。'
    if ev_conflicts:
        reason = '；'.join(ev_conflicts)
    elif diag_context.get('discard_device') and not multipath and trace_conclusion == 'interrupted':
        interrupted_at = diag_context['discard_device']
        conclusion = 'interrupted'
        reason = f'{interrupted_at} 的最优匹配为丢弃路由，控制面无法转发该目标。'
        impact = '该路由表中的目标流量将被丢弃，需复核实际流量入口。'
        suggestion = '核对目标前缀、VRF、路由来源和是否为预期的汇总防环路由。'
    elif endpoint_down or if_down:
        fault = endpoint_state if endpoint_down else if_down[0]
        location = f"{fault.get('device_name') or fault.get('device_id')} {fault.get('interface_name')}"
        reason = f"实时采集确认 {location} 为 DOWN，需确认是否处于实际业务转发路径。"
        if (not multipath and not transition and source_capable and not probe_error and not probe_ok and observed.get('loss_percent') == 100
                and not endpoint_down and not any(h.get('is_ecmp') or len(h.get('egress_interfaces', [])) > 1 for h in hops)
                and any(h.get('device_id') == fault['device_id'] and h.get('status') == 'blocked' for h in hops)):
            conclusion, interrupted_at = 'interrupted', location
            impact = '指定源 ICMP 全部丢包，当前路径出接口 DOWN。'

        suggestion = '核对接口管理状态、物理链路、绑定关系及冗余路径。'
    elif has_success and trace_conclusion == 'reachable' and not ev_gaps:
        conclusion = 'reachable'
        reason = '指定源设备 ICMP 响应成功，路径证据一致。'
        impact, suggestion = '本次 ICMP 探测可达', '应用端口仍须单独验证。'
    else:
        reason = '；'.join(ev_gaps) or '未取得可验证的路径结论'
    if final_latency is not None and hops and hops[-1].get('ip') == target_ip:
        hops[-1]['rtt_ms'] = [final_latency]
    return {
        "success": True, "timestamp": _beijing_now_iso(), "diagnosis_run_id": run_id,
        "snapshot": {
            "run_id": run_id, "started_at": started_at, "finished_at": _beijing_now_iso(),
            "primary_sources": {"probe": probe_origin, "interfaces": "live_textfsm", "route": "live_cli" if diag_context.get('force_live_route') else "route_cache", "arp": "live_cli" if source_dev_id else "unknown", "return_path": "live_cli" if return_path_status == 'collected' else "unknown"},
            "route_cache_hits": diag_context.get('route_cache_hits', 0), "command_cache_hits": diag_context.get('command_cache_hits', 0),
            "evidence_conflicts": ev_conflicts, "evidence_gaps": ev_gaps, "is_cached": False,
        },
        "source_ip": source_ip, "target_ip": target_ip, "port": port, "protocol": protocol, "steps": steps, "hops": hops,
        "forward_path": {"multipath": bool(diag_context.get("multipath")), "status": "collected" if trace_success else "failed", "conclusion": trace_conclusion, "hops": hops, "log": trace_log},
        "return_path": {"symmetry": symmetry, "multipath": bool(reverse_context.get("multipath")), "status": return_path_status, "conclusion": return_trace_conclusion, "hops": return_hops, "reason": return_path_reason, "log": return_trace_log, "source_device": {"id": target_managed_device.get('id'), "hostname": target_managed_device.get('hostname')} if target_managed_device else None},
        "report": {
            "conclusion": conclusion, "interrupted_at": interrupted_at if conclusion == "interrupted" else "",
            "reason": reason, "impact": impact, "suggestion": suggestion, "confidence": confidence, "evidence": evidence,
            "diagnostic_status": diagnostic_status, "evidence_conflicts": ev_conflicts, "evidence_gaps": ev_gaps,
            "evidence_quality": ev_quality, "acl_evidence": diag_context.get('acl_evidence', []),
            "interface_states": diag_context.get('path_interface_states', []),
            "probe_attempts": attempts, "probe_origin": probe_origin, "probe_success": None if probe_error else probe_ok, "repair_commands": repair_commands,
        },
    }
