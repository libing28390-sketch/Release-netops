import asyncio
import ipaddress
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from netmiko import ConnectHandler
from core.interface_utils import normalize_interface_name
from database import get_db_connection
from services.connectivity_service import _load_device, run_probe_async
from services.ip_locator_service import ( _build_ssh_params,  _check_local_device_ip,  _send_command,  locate_ip_async_with_options,  lookup_neighbor_device,)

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
    hw, jun = p in ('huawei_vrp', 'h3c_comware'), p == 'juniper_junos'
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

def _endpoint_attachment(conn, target_ip: str) -> dict | None:
    try:
        row = conn.execute(
            "SELECT ip, mac, hostname, switch_id, switch_port, last_seen, is_active FROM network_endpoints "
            "WHERE TRIM(ip) = ? AND COALESCE(is_active, 1) = 1 ORDER BY last_seen DESC LIMIT 1",
            (target_ip.strip(),),
        ).fetchone()
        return dict(row) if row else None
    except Exception:
        return None

def _resolve_endpoint_device(conn, endpoint: dict | None) -> dict | None:
    ep_id = str((endpoint or {}).get('switch_id') or '').strip()
    if not ep_id:
        return None
    try:
        row = conn.execute("SELECT id, hostname, ip_address, platform FROM devices WHERE id = ? OR hostname = ? LIMIT 1", (ep_id, ep_id)).fetchone()
        return dict(row) if row else None
    except Exception:
        return None

def _persisted_interface_state(conn, device_id: str, interface_name: str) -> dict:
    wanted = normalize_interface_name(interface_name).lower()
    if not wanted:
        return {'state': 'unknown', 'source': 'none'}
    candidates: list[dict] = []
    try:
        for row in conn.execute("SELECT interface_name, admin_status, oper_status, last_seen FROM interfaces WHERE device_id = ?", (device_id,)).fetchall():
            item = dict(row)
            if normalize_interface_name(item.get('interface_name')).lower() == wanted:
                candidates.append({
                    'interface_name': item.get('interface_name') or interface_name,
                    'admin_status': _normalize_link_status(item.get('admin_status')),
                    'oper_status': _normalize_link_status(item.get('oper_status')),
                    'last_seen': item.get('last_seen') or '', 'source': 'interfaces',
                })
    except Exception:
        pass
    try:
        for row in conn.execute("SELECT interface_name, status, ts FROM interface_telemetry_raw WHERE device_id = ? ORDER BY ts DESC", (device_id,)).fetchall():
            item = dict(row)
            if normalize_interface_name(item.get('interface_name')).lower() == wanted:
                st = _normalize_link_status(item.get('status'))
                candidates.append({'interface_name': item.get('interface_name') or interface_name, 'admin_status': st, 'oper_status': st, 'last_seen': item.get('ts') or '', 'source': 'interface_telemetry_raw'})
                break
    except Exception:
        pass
    if not candidates:
        return {'state': 'unknown', 'source': 'none', 'interface_name': interface_name}
    down = next((c for c in candidates if c['admin_status'] == 'down' or c['oper_status'] == 'down'), None)
    if down:
        return {'state': 'down', **down}
    sel = next((c for c in candidates if c['admin_status'] == 'up' or c['oper_status'] == 'up'), candidates[-1])
    return {'state': 'up' if (sel['admin_status'] == 'up' or sel['oper_status'] == 'up') else 'unknown', **sel}

async def _refresh_device_interface_state(device_id: str, interface_name: str) -> dict:
    device_id, interface_name = str(device_id or '').strip(), str(interface_name or '').strip()
    if not device_id or not interface_name:
        return {'state': 'unknown', 'source': 'interface_target_incomplete'}
    try:
        device = await asyncio.to_thread(_load_device, device_id)
        if not device:
            return {'state': 'unknown', 'source': 'endpoint_device_not_found'}
        from services.operational_data_service import collect_operational_data
        payload = await asyncio.to_thread(collect_operational_data, device, categories=['interfaces'], auth_role='auto')
        cat = next((c for c in (payload.get('categories') or []) if c.get('key') == 'interfaces'), {})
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

async def _refresh_endpoint_interface_state(endpoint: dict | None) -> dict:
    ep_dev, ep_port = str((endpoint or {}).get('switch_id') or '').strip(), str((endpoint or {}).get('switch_port') or '').strip()
    if not ep_dev or not ep_port:
        return {'state': 'unknown', 'source': 'endpoint_cache_incomplete'}
    res = await _refresh_device_interface_state(ep_dev, ep_port)
    res['endpoint_source'] = (endpoint or {}).get('source_type') or 'network_endpoints'
    return res

async def _validate_path_interfaces(hops: list[dict], endpoint_state: dict | None = None) -> dict:
    targets: dict[tuple[str, str], dict] = {}
    for hop in (hops or []):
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
        targets.setdefault(key, {
            'device_id': str(endpoint_state['device_id']), 'interface_name': endpoint_state['interface_name'],
            'device_name': endpoint_state.get('device_name') or endpoint_state['device_id'], 'kind': 'target_access',
        })
    async def collect(item: dict) -> dict:
        try:
            res = await asyncio.wait_for(_refresh_device_interface_state(item['device_id'], item['interface_name']), timeout=20)
        except Exception as exc:
            res = {'state': 'unknown', 'source': 'live_textfsm_timeout', 'error': str(exc)}
        return {**item, **res, 'collected_at': _beijing_now_iso(), 'is_cached': False}
    records = []
    if endpoint_state and endpoint_state.get('source') == 'live_textfsm':
        records.append({**endpoint_state, 'kind': 'target_access', 'collected_at': endpoint_state.get('last_seen') or _beijing_now_iso(), 'is_cached': False})
    if targets:
        records.extend(await asyncio.gather(*(collect(item) for item in targets.values())))
    return {
        'records': records, 'down': [r for r in records if r.get('state') == 'down'],
        'degraded': [r for r in records if r.get('health') == 'degraded'],
        'unknown': [r for r in records if r.get('state') == 'unknown'],
        'source': 'live_textfsm', 'collected_at': _beijing_now_iso(), 'is_cached': False,
    }

async def _evaluate_endpoint_attachment(conn, target_ip: str) -> dict:
    ep = _endpoint_attachment(conn, target_ip)
    if not ep:
        return {'state': 'unknown', 'source': 'endpoint_not_found'}
    ep_dev = _resolve_endpoint_device(conn, ep)
    refresh_ep = {**ep, 'switch_id': ep_dev['id']} if (ep_dev and str(ep_dev.get('id')) != str(ep.get('switch_id'))) else ep
    live = await _refresh_endpoint_interface_state(refresh_ep)
    if live.get('state') in {'up', 'down'}:
        return {**live, 'endpoint': ep}
    if ep_dev:
        persisted = _persisted_interface_state(conn, ep_dev['id'], ep.get('switch_port') or '')
        if persisted.get('state') in {'up', 'down'}:
            return {**persisted, 'source': f"{persisted.get('source')}_fallback", 'device_id': ep_dev['id'], 'device_name': ep_dev.get('hostname') or ep_dev['id'], 'endpoint': ep}
    return {**live, 'endpoint': ep, 'device_id': ep_dev.get('id') if ep_dev else ep.get('switch_id')}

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
    flow_match = bool(source_ip and target_ip) and source_ip.lower() in low and target_ip.lower() in low
    if flow_match and re.search(r'\b(deny|drop|discard|reject)\b', low):
        return {**ev, 'decision': 'deny', 'reason': f'{direction} 方向发现与当前五元组相关的显式拒绝规则。'}
    if flow_match and re.search(r'\b(permit|allow|accept)\b', low):
        return {**ev, 'decision': 'permit', 'reason': f'{direction} 方向发现与当前五元组相关的显式放行规则。'}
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
    for key, msg in (('cef_verified', 'FIB/CEF 转发面证据未知'), ('acl_verified', 'ACL/策略五元组判定未知'), ('perf_warning', '接口计数器或设备性能证据未知'), ('ha_verified', 'HA 状态未知')):
        if diag_context.get(key) is None:
            gaps.append(msg)
    if return_path_status != 'collected':
        gaps.append('回程路径未完成实时验证')
    return {'gaps': gaps, 'confidence_cap': 70 if gaps else 100, 'status': 'unknown' if gaps else 'complete'}

def _managed_device_by_ip(conn, ip_address: str) -> dict | None:
    norm = str(ip_address or '').strip()
    if not norm:
        return None
    for sql in (
        "SELECT id, hostname, role FROM devices WHERE TRIM(ip_address) = ? LIMIT 1",
        "SELECT d.id, d.hostname, d.role FROM ip_addresses ip JOIN devices d ON ip.device_id = d.id WHERE TRIM(ip.address) = ? LIMIT 1",
        "SELECT d.id, d.hostname, d.role FROM ip_inventory inv JOIN devices d ON inv.device_id = d.id WHERE TRIM(inv.ip) = ? LIMIT 1",
    ):
        try:
            row = conn.execute(sql, (norm,)).fetchone()
            if row:
                return dict(row)
        except Exception:
            continue
    return None

def _annotate_hop_interfaces(hops: list[dict]) -> list[dict]:
    out: list[dict] = []
    for hop in (hops or []):
        item = dict(hop)
        ing = item.get('ingress_interface') or ''
        egr = item.get('egress_interface') or item.get('interface_name') or ''
        item.update({'ingress_interface': ing, 'egress_interface': egr, 'interface_evidence_status': 'complete' if (ing and egr) else ('partial' if (ing or egr) else 'unknown')})
        out.append(item)
    return out

async def _collect_target_endpoint_state(target_ip: str) -> dict:
    conn = get_db_connection()
    try:
        return await _evaluate_endpoint_attachment(conn, target_ip)
    finally:
        conn.close()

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
        for raw in output.splitlines():
            line = raw.strip()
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

def _safe_preload_rows(active_conn, sp_name: str, sql: str, params: tuple = (), *, owns: bool = False) -> list:
    sp_created = False
    try:
        active_conn.execute(f"SAVEPOINT {sp_name}")
        sp_created = True
        rows = (active_conn.execute(sql, params) if params else active_conn.execute(sql)).fetchall()
        active_conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        return rows
    except Exception as exc:
        logger.warning("Diagnose trace preload query %s failed: %s", sp_name, exc)
        if sp_created:
            try:
                active_conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                active_conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                return []
            except Exception:
                pass
        if owns:
            try:
                active_conn.rollback()
            except Exception:
                pass
        return []

def _preload_trace_graph(conn, target_ip: str) -> dict:
    link_adj, vrf_by_dev_ip, local_ip_devices, dev_by_ip, dev_by_host = {}, {}, set(), {}, {}
    owns = conn is None
    active_conn = get_db_connection() if owns else conn
    try:
        for r in _safe_preload_rows(active_conn, "sp_preload_topo_links", "SELECT source_device_id, source_port_normalized, source_hostname, target_device_id, target_port_normalized, target_hostname FROM topology_links", owns=owns):
            sd, sp = str(r['source_device_id'] or ''), str(r['source_port_normalized'] or '').lower()
            td, tp = str(r['target_device_id'] or ''), str(r['target_port_normalized'] or '').lower()
            if sd and sp:
                link_adj.setdefault((sd, sp), str(r['target_hostname'] or ''))
            if td and tp:
                link_adj.setdefault((td, tp), str(r['source_hostname'] or ''))
        for r in _safe_preload_rows(active_conn, "sp_preload_vrfs", "SELECT ip.device_id, ip.address, v.vrf_name FROM ip_addresses ip JOIN vrfs v ON v.id = ip.vrf_id WHERE ip.vrf_id IS NOT NULL", owns=owns):
            if r['device_id'] and r['address'] and r['vrf_name']:
                vrf_by_dev_ip[(str(r['device_id']), str(r['address']).strip())] = str(r['vrf_name'])
        tip = target_ip.strip()
        if tip:
            for r in _safe_preload_rows(active_conn, "sp_preload_local_ip", "SELECT device_id FROM ip_addresses WHERE address = ? UNION SELECT device_id FROM ip_inventory WHERE ip = ?", (tip, tip), owns=owns):
                if r['device_id']:
                    local_ip_devices.add(str(r['device_id']))
        for r in _safe_preload_rows(active_conn, "sp_preload_devices", "SELECT id, hostname, ip_address, platform, role, cpu_usage, memory_usage FROM devices", owns=owns):
            d = dict(r)
            if d.get('ip_address'):
                dev_by_ip[str(d['ip_address']).strip()] = d
            if d.get('hostname'):
                dev_by_host[str(d['hostname']).strip().lower()] = d
    finally:
        if owns:
            active_conn.close()
    return {'link_adj': link_adj, 'vrf_by_dev_ip': vrf_by_dev_ip, 'local_ip_devices': local_ip_devices, 'dev_by_ip': dev_by_ip, 'dev_by_host': dev_by_host}

def _resolve_neighbor_from_snapshot(snapshot: dict, neighbor_host: str | None, next_hop_ip: str | None) -> dict | None:
    nh = str(next_hop_ip or '').strip()
    if nh and nh in snapshot['dev_by_ip']:
        return snapshot['dev_by_ip'][nh]
    host = str(neighbor_host or '').strip().lower()
    if host:
        return snapshot['dev_by_host'].get(host) or snapshot['dev_by_host'].get(host.split('.', 1)[0])
    return None

async def trace_route_path_async(conn, start_device_id: str, target_ip: str, vrf: str = None, *, source_ip: str = '', protocol: str = '', port: int = 0) -> tuple[list[dict], str, str, dict]:
    last_log = ""
    diag_context = {
        "cef_verified": None, "cef_logs": "", "bgp_verified": None, "bgp_logs": "",
        "ha_verified": None, "ha_logs": "", "perf_logs": "", "perf_warning": None, "perf_details": [],
        "route_sources": [], "vrf_logs": "", "acl_logs": "", "acl_verified": None, "acl_evidence": [],
        "endpoint_state": {}, "force_live_route": True, "route_cache_hits": 0, "command_cache_hits": 0,
        "live_commands": [], "path_interface_states": [],
    }
    device_cache: dict[str, dict] = {}
    trace_snapshot = _preload_trace_graph(conn, target_ip)
    def load_trace_device(device_id: str):
        key = str(device_id)
        if key not in device_cache and (d := _load_device(device_id)):
            device_cache[key] = d
        return device_cache.get(key)
    def lookup_neighbor_cached(neighbor_host: str | None, next_hop_ip: str | None) -> dict | None:
        found = _resolve_neighbor_from_snapshot(trace_snapshot, neighbor_host, next_hop_ip)
        return found if (found is not None or conn is None) else lookup_neighbor_device(conn, neighbor_host, next_hop_ip)
    def merge_hops(hops_a: list[dict], hops_b: list[dict]) -> list[dict]:
        merged = []
        for i in range(max(len(hops_a), len(hops_b))):
            if i < len(hops_a) and i < len(hops_b):
                ha, hb = hops_a[i], hops_b[i]
                if ha["ip"] == hb["ip"] and ha["device_name"] == hb["device_name"]:
                    merged.append(ha)
                else:
                    st = next((s for s in ("blocked", "timeout", "warning") if s in (ha["status"], hb["status"])), "active")
                    merged.append({
                        "hop": ha["hop"], "ip": f"{ha['ip']} | {hb['ip']}", "device_name": f"{ha['device_name']} | {hb['device_name']}",
                        "device_id": None, "device_type": ha["device_type"] if ha["device_type"] == hb["device_type"] else "router",
                        "status": st, "detail": f"Path 1: {ha['detail']} || Path 2: {hb['detail']}", "is_ecmp": True, "paths": [ha, hb],
                    })
            else:
                merged.append(hops_a[i] if i < len(hops_a) else hops_b[i])
        return merged
    async def resolve_branches(dev_label: str, hop_count: int, visited_ids: set, current_vrf: str, current_hop: dict, branch_specs: list[tuple[str, str | None]], mode_label: str) -> tuple[list[dict], str]:
        results = []
        for nh, neighbor_host in branch_specs:
            nd = lookup_neighbor_cached(neighbor_host, nh)
            if not nd:
                results.append(([current_hop, {"hop": hop_count + 1, "ip": nh, "device_name": neighbor_host or f"未知网关 ({nh})", "device_id": None, "device_type": "unknown", "status": "timeout", "detail": "无法跳转：未在系统资产中发现下一跳邻居设备"}], "interrupted"))
            elif nd['id'] in visited_ids:
                results.append(([current_hop, _dev_hop(nd, hop_count + 1, "blocked", "检测到路由环路 (Routing loop detected)")], "interrupted"))
            else:
                next_vrf = trace_snapshot['vrf_by_dev_ip'].get((str(nd['id']), str(nh or '').strip()), 'default')
                if next_vrf != current_vrf:
                    diag_context["vrf_logs"] += f"[{dev_label}] ({mode_label}) Path crossed VRF boundary from {current_vrf} to {next_vrf} on neighbor {nd.get('hostname')}\n"
                sub_hops, sub_conc = await trace_recursive(nd['id'], hop_count + 1, visited_ids, next_vrf)
                results.append(([current_hop] + sub_hops, sub_conc))
        if not results:
            return [current_hop], "interrupted"
        if len(results) == 1:
            return results[0]
        return merge_hops(results[0][0], results[1][0]), ("reachable" if all(c == "reachable" for _, c in results) else "interrupted")
    async def trace_recursive(current_device_id: str, hop_count: int, visited_ids: set, current_vrf: str = 'default') -> tuple[list[dict], str]:
        nonlocal last_log
        if hop_count > 15:
            return [{"hop": hop_count, "ip": "*", "device_name": "超时节点", "device_type": "unknown", "status": "timeout", "detail": "超出最大诊断跳数 (TTL Exceeded)"}], "interrupted"
        dev = load_trace_device(current_device_id)
        if not dev:
            return [], "interrupted"
        dev_label = dev.get('hostname') or dev.get('ip_address')
        visited_ids = visited_ids | {dev['id']}
        platform = dev.get('platform') or 'cisco_ios'
        offline_matches = [] if diag_context.get('force_live_route') else match_route_offline(current_device_id, target_ip, current_vrf, conn=conn)
        if offline_matches:
            diag_context['route_cache_hits'] = int(diag_context.get('route_cache_hits') or 0) + 1
            matched_vrf = offline_matches[0].get('vrf_name', 'default')
            if current_vrf != matched_vrf:
                diag_context["vrf_logs"] += f"[{dev_label}] Route matched in vrf {matched_vrf} (leaked from {current_vrf})\n"
            unique_paths = [(r['next_hop'], r['interface']) for r in offline_matches]
            route_lines = ["[路由缓存命中] 最长前缀匹配 (LPM) 结果:"] + [f"  * {r['prefix']}/{r['prefix_len']} via {r['next_hop']} ({r['interface']}) [Protocol: {r['protocol']}]" for r in offline_matches]
            route_source = "Static/Connected"
            for r in offline_matches:
                rs = _route_source_from_text(r['protocol'])
                if rs != 'Static/Connected':
                    route_source = rs
            last_log += f"\n[{dev_label}] (本地缓存匹配)\n" + "\n".join(route_lines) + "\n"
            diag_context["route_sources"].append({"device": dev_label, "source": route_source})
            diag_context["cef_logs"] += f"[{dev_label}]# CEF Status (Cached/Verified)\n"
            diag_context["cef_verified"] = True
            if route_source == "BGP":
                diag_context["bgp_logs"] += f"[{dev_label}]# BGP Status (Cached/Verified)\n"
                diag_context["bgp_verified"] = True
            extra_res = {"cpu_usage": dev.get('cpu_usage', 0), "memory_usage": dev.get('memory_usage', 0)}
            if any(nh in ("directly connected", "local", "") or not nh or "loopback" in intf.lower() for nh, intf in unique_paths):
                if target_ip.strip() == str(dev.get('ip_address') or '').strip() or str(dev['id']) in trace_snapshot['local_ip_devices']:
                    return [_dev_hop(dev, hop_count, "active", "Reached target local interface", **extra_res), _target_hop(hop_count + 1, target_ip, "active", "到达目标 (环回口/本地接口)")], "reachable"
                from services.ip_locator_service import _get_cached_arp, _get_cached_endpoint
                cached = _get_cached_arp(target_ip) or _get_cached_endpoint(target_ip)
                cur = _dev_hop(dev, hop_count, "active", "directly connected", interface_name=unique_paths[0][1] if unique_paths else "", **extra_res)
                if cached and cached.get('mac'):
                    return [cur, _target_hop(hop_count + 1, target_ip, "active", f"到达目标 (MAC: {cached['mac']})")], "reachable"
                return [cur, _target_hop(hop_count + 1, target_ip, "timeout", "主机无响应 (ARP Missing)")], "interrupted"
            detail = "ECMP Paths: " + ", ".join(f"{nh} via {i}" for nh, i in unique_paths) if len(unique_paths) > 1 else f"Next-hop: {unique_paths[0][0]} via {unique_paths[0][1]}"
            cur = _dev_hop(dev, hop_count, "active", detail, interface_name=unique_paths[0][1] if len(unique_paths) == 1 else "", egress_interfaces=[i for _, i in unique_paths], **extra_res)
            specs = [(nh, trace_snapshot['link_adj'].get((str(dev['id']), normalize_interface_name(i).lower()))) for nh, i in unique_paths[:2]]
            return await resolve_branches(dev_label, hop_count, visited_ids, current_vrf, cur, specs, "Offline")
        conn_params, client = _build_ssh_params(dev), None
        async def run_cmd(command: str) -> str:
            nonlocal client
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
                return str(reg.get('raw_output') or '')
            if client is None:
                ssh_port = int(dev.get('port') or dev.get('management_port') or 22)
                from drivers.ssh_compat import is_ssh_port_open
                if not is_ssh_port_open(dev_ip, ssh_port):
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
                last_log += route_output + "\n"
            except Exception as e:
                last_log += f"Error executing route check: {e}\n"
                return [_dev_hop(dev, hop_count, "blocked", f"执行路由查询失败: {e}")], "interrupted"
            unique_paths = parse_route_output(route_output, platform)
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
                    if any(t in cef_l for t in ("no route", "not found", "drop", "not in table")) or (len(cef_out.strip()) < 10 and "0.0.0.0" not in target_ip):
                        diag_context["cef_verified"] = False
                    elif cef_out.strip():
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
                if hl.count("master") >= 2:
                    diag_context["ha_verified"] = False
                    diag_context["ha_logs"] += "WARNING: Dual Master split-brain state detected!\n"
                elif ha_out.strip() and any(t in hl for t in ('master', 'backup', 'active', 'standby', 'vrrp', 'hsrp')):
                    diag_context["ha_verified"] = True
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
                return [_dev_hop(dev, hop_count, "blocked", "无目标路由 (Routing blackhole)")], "interrupted"
            if any(nh in ("directly connected", "local", "") or not nh or "loopback" in intf.lower() for nh, intf in unique_paths):
                is_local = target_ip.strip() == (dev.get('ip_address') or '').strip()
                if not is_local and conn is not None:
                    try:
                        is_local = bool(
                            conn.execute("SELECT ip.address FROM ip_addresses ip WHERE ip.device_id = ? AND ip.address = ?", (dev['id'], target_ip.strip())).fetchone()
                            or conn.execute("SELECT ip FROM ip_inventory WHERE device_id = ? AND ip = ?", (dev['id'], target_ip.strip())).fetchone()
                        )
                    except Exception:
                        pass
                if not is_local:
                    try:
                        is_local = bool(_check_local_device_ip(dev, target_ip, vrf))
                    except Exception:
                        pass
                if is_local:
                    return [_dev_hop(dev, hop_count, "active", "Reached target local interface"), _target_hop(hop_count + 1, target_ip, "active", "到达目标 (环回口/本地接口)")], "reachable"
                cmd_arp = _vendor_cmd('arp', platform, target_ip=target_ip, vrf=current_vrf)
                last_log += f"[{dev_label}]# {cmd_arp}\n"
                try:
                    arp_out = await run_cmd(cmd_arp)
                    last_log += arp_out + "\n"
                except Exception as e:
                    last_log += f"Error executing ARP check: {e}\n"
                    return [_dev_hop(dev, hop_count, "blocked", f"ARP查询失败: {e}")], "interrupted"
                cur = _dev_hop(dev, hop_count, "active", "directly connected", interface_name=unique_paths[0][1] if unique_paths else "")
                if re.search(r'\b' + re.escape(target_ip) + r'\b', arp_out):
                    mac_m = _MAC_RE.search(arp_out)
                    return [cur, _target_hop(hop_count + 1, target_ip, "active", f"到达目标 (MAC: {mac_m.group(1) if mac_m else 'Unknown MAC'})")], "reachable"
                return [cur, _target_hop(hop_count + 1, target_ip, "timeout", "主机无响应 (ARP Missing)")], "interrupted"
            detail = "ECMP Paths: " + ", ".join(f"{nh} via {i}" for nh, i in unique_paths) if len(unique_paths) > 1 else f"Next-hop: {unique_paths[0][0]} via {unique_paths[0][1]}"
            cur = _dev_hop(dev, hop_count, "active", detail, interface_name=unique_paths[0][1] if len(unique_paths) == 1 else "", egress_interfaces=[i for _, i in unique_paths])
            cmd_nb = _vendor_cmd('lldp', platform)
            last_log += f"[{dev_label}]# {cmd_nb}\n"
            try:
                nb_out = await run_cmd(cmd_nb)
                last_log += nb_out + "\n"
            except Exception as e:
                last_log += f"Error executing neighbor check: {e}\n"
                nb_out = ""
            if "not enabled" in nb_out.lower() or "% lldp is not enabled" in nb_out.lower():
                last_log += f"[{dev_label}]# LLDP disabled; neighbor discovery stopped\n"
            specs = [(nh, parse_neighbors_output(nb_out, i, platform)) for nh, i in unique_paths[:2]]
            return await resolve_branches(dev_label, hop_count, visited_ids, current_vrf, cur, specs, "Online")
        except DeviceConnectionError as conn_err:
            last_log += f"Connection failed to {dev_label}: {conn_err}\n"
            return [_dev_hop(dev, hop_count, "blocked", f"连接设备失败: {conn_err}")], "interrupted"
        finally:
            if client is not None:
                try:
                    await asyncio.to_thread(client.disconnect)
                except Exception:
                    pass
    hops, conclusion = await trace_recursive(start_device_id, 1, set(), vrf or 'default')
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
            'detail': res.get('detail') or last_result.get('error') or '', 'collected_at': ts, 'source': 'live_probe', 'is_cached': False,
        })
        if ok:
            break
    return last_result, attempts

def _step(name: str, status: str, message: str, log: str, **extra) -> dict:
    return {"name": name, "status": status, "message": message, "log": log, **extra}

async def run_diagnose_async(source_ip: str, target_ip: str, port: int = 443, protocol: str = 'TCP', vrf: str = None, src_vrf: str = None) -> dict:
    active_vrf = vrf or src_vrf
    run_id, started_at = _new_diagnosis_run_id(), _beijing_now_iso()
    steps: list[dict] = [
        _step(
            "P0. VRF 发现 (VRF Discovery)", "success",
            f"已使用用户指定 VRF 路由上下文: {active_vrf}" if active_vrf else "未指定 VRF 上下文，默认使用全局路由表 (Global Table)。",
            f"VRF Context Specified: {active_vrf}" if active_vrf else "No VRF context specified. Fallback to global table.",
        )
    ]
    locate_res, source_dev_id, source_dev_hostname = None, None, None
    with get_db_connection() as conn:
        try:
            if (src_dev := _managed_device_by_ip(conn, source_ip)):
                source_dev_id, source_dev_hostname = src_dev['id'], src_dev['hostname']
        except Exception as e:
            logger.warning(f"Error pre-checking source_ip in DB: {e}")
    if source_dev_id:
        steps.append(_step("P1. 资产发现 (Asset Discovery)", "success", f"定位成功：源 IP {source_ip} 为设备 {source_dev_hostname} 的本地接口/环回口，跳过接入交换机定位。", f"Source IP {source_ip} is a local/loopback IP of network device {source_dev_hostname} (ID: {source_dev_id})."))
    else:
        try:
            locate_res = await locate_ip_async_with_options(source_ip, force_refresh=False)
            if locate_res and locate_res.get('found') and locate_res.get('locations'):
                primary = next((l for l in locate_res['locations'] if not l.get('is_uplink')), locate_res['locations'][0])
                steps.append(_step("P1. 资产发现 (Asset Discovery)", "success", f"定位成功：源主机 {source_ip} 接入交换机 {primary.get('switch_name')}:{primary.get('port')}", f"Locate Result:\n{locate_res}"))
            else:
                steps.append(_step("P1. 资产发现 (Asset Discovery)", "warning", f"定位警告：未能在交换机 MAC 表中精确定位到 {source_ip}，将从默认网关发起追踪。", "Locate Result: Not Found in MAC table. Proceeding via gateway route."))
        except Exception as e:
            steps.append(_step("P1. 资产发现 (Asset Discovery)", "warning", f"定位失败: {e}。将从服务器侧直接开始路径分析。", f"Error: {e}"))
    if not source_dev_id and locate_res and locate_res.get('found') and locate_res.get('locations'):
        sw_name = next((l for l in locate_res['locations'] if not l.get('is_uplink')), locate_res['locations'][0]).get('switch_name')
        if sw_name:
            with get_db_connection() as conn:
                try:
                    if (row := conn.execute("SELECT id FROM devices WHERE hostname = ? OR TRIM(ip_address) = ?", (sw_name, sw_name.strip())).fetchone()):
                        source_dev_id = row['id']
                except Exception:
                    pass
    arp_found, arp_row = False, None
    if not source_dev_id:
        with get_db_connection() as conn:
            try:
                if (row := conn.execute("SELECT ip_address, mac_address, device_id, interface_name FROM arp_table WHERE TRIM(ip_address) = ? LIMIT 1", (source_ip.strip(),)).fetchone()):
                    arp_row = {**dict(row), 'target_ip': row['ip_address'], 'mac': row['mac_address'], 'arp_source': json.dumps({'device_id': row['device_id'], 'interface': row['interface_name']})}
                    arp_found, source_dev_id = True, row['device_id']
            except Exception:
                pass
    is_direct_subnet = False
    src_dev_obj = _load_device(source_dev_id) if source_dev_id else None
    if src_dev_obj:
        reg = await _execute_registry_diagnostic_action(src_dev_obj, 'get_route_table_vrf' if active_vrf else 'get_route_table', parameters={'vrf': active_vrf} if active_vrf else None)
        if reg is not None:
            if reg.get('success'):
                try:
                    t_obj = ipaddress.ip_address(target_ip)
                except ValueError:
                    t_obj = None
                for rec in (reg.get('records') or []):
                    prefix = str(rec.get('prefix') or '').strip()
                    if not t_obj or not prefix:
                        continue
                    try:
                        net = ipaddress.ip_network(prefix, strict=False)
                    except ValueError:
                        continue
                    rp = str(rec.get('protocol') or rec.get('route_type') or '').lower()
                    if t_obj in net and (not rp or rp in {'connected', 'local', 'direct'}):
                        is_direct_subnet = True
                        break
        else:
            cmd = _vendor_cmd('route', src_dev_obj.get('platform') or 'cisco_ios', target_ip=target_ip, vrf=active_vrf)
            try:
                r_out = await asyncio.to_thread(_send_command, src_dev_obj, cmd, True)
                is_direct_subnet = "directly connected" in r_out.lower() or "connected" in r_out.lower()
            except Exception:
                pass
    steps.append(_step("P2. 目标分类 (Target Classification)", "success", f"目标分类完成：目标 IP {target_ip} 属于 {'直连' if is_direct_subnet else '远程'} 网段。", f"Subnet Classification: {'DIRECT_SUBNET' if is_direct_subnet else 'REMOTE_SUBNET'}"))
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
                if re.search(r'\b' + re.escape(target_ip) + r'\b', arp_out) and (mm := _MAC_RE.search(arp_out)):
                    target_mac = mm.group(1)
            except Exception as e:
                arp_log += f"Error executing ARP check: {e}\n"
    if arp_found or target_mac:
        mac_show = target_mac or (arp_row.get('mac') if arp_row else 'N/A')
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
    endpoint_state_task = asyncio.create_task(_collect_target_endpoint_state(target_ip)) if source_dev_id else None
    hops, trace_success, trace_conclusion, trace_log, diag_context = [], False, "interrupted", "", {}
    return_hops, return_trace_log, return_path_status, return_trace_conclusion, target_managed_device = [], "", 'unavailable', 'unknown', None
    return_path_reason = '目标 IP 未映射到可执行设备侧路由查询的受管网络设备。'
    if source_dev_id:
        with get_db_connection() as conn:
            target_managed_device = _managed_device_by_ip(conn, target_ip)
        try:
            hops, trace_conclusion, trace_log, diag_context = await trace_route_path_async(None, source_dev_id, target_ip, active_vrf, source_ip=source_ip, protocol=protocol, port=port)
            trace_success = True
            if target_managed_device and str(target_managed_device.get('id')) != str(source_dev_id):
                try:
                    return_hops, return_trace_conclusion, return_trace_log, _ = await trace_route_path_async(None, str(target_managed_device['id']), source_ip, active_vrf, source_ip=target_ip, protocol=protocol, port=port)
                    return_path_status = 'collected'
                    return_path_reason = f"已从受管目标设备 {target_managed_device.get('hostname') or target_managed_device['id']} 执行回程路由递归。"
                except Exception as exc:
                    return_path_status, return_path_reason, return_trace_log = 'failed', f'回程设备侧路由递归失败：{exc}', f'Error during return-path recursive trace: {exc}'
            elif target_managed_device:
                return_path_status, return_path_reason = 'same_device', '源与目标映射到同一受管设备，不执行独立回程递归。'
        except Exception as e:
            trace_log = f"Error during recursive trace: {e}\n"
    hops, return_hops = _annotate_hop_interfaces(hops), _annotate_hop_interfaces(return_hops)
    if trace_success and trace_conclusion == "reachable":
        p5_step = _step("P5. 路由递归 (Route Recursion)", "success", f"路径连通：路径递归成功，共跳转 {len(hops)} 个三层中继节点。", trace_log)
    elif trace_success:
        reason_str = f"路径停止在第 {hops[-1]['hop']} 跳: {hops[-1]['device_name']} ({hops[-1]['detail']})" if hops else "中间中继节点断开"
        p5_step = _step("P5. 路由递归 (Route Recursion)", "warning", f"路径中断：{reason_str}。", trace_log)
    else:
        p5_step = _step("P5. 路由递归 (Route Recursion)", "warning", "未能执行设备侧递归路由跟踪，回退到全局默认路由表寻路。", "Recursive routing trace skipped / failed.")
    steps.append(p5_step)
    endpoint_state = {}
    if endpoint_state_task:
        try:
            endpoint_state = await endpoint_state_task
        except Exception as exc:
            endpoint_state = {'state': 'unknown', 'source': 'endpoint_refresh_error', 'error': str(exc)}
    path_if_ev = await _validate_path_interfaces(hops, endpoint_state)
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
    icmp_ok, tcp_ok, icmp_attempts, tcp_attempts, final_latency = False, False, [], [], None
    if proto_up == 'ICMP':
        icmp_detail, ping_log = "", ""
        try:
            probe, icmp_attempts = await _run_stabilized_probe({"target": target_ip, "tests": ['ping'], "source_device_id": source_dev_id, "source_interface": source_ip if source_dev_id else ''})
            pr = probe.get('tests', {}).get('ping', {})
            icmp_ok = bool(pr.get('success', False))
            avg_rtt = pr.get('rtt', {}).get('avg')
            if icmp_ok and avg_rtt is not None:
                final_latency = avg_rtt
            icmp_detail = f"丢包率 {pr.get('loss_percent', 100)}%" + (f", 延迟 {avg_rtt} ms" if avg_rtt is not None else "")
            ping_log = pr.get('output', '')
        except Exception as e:
            icmp_detail, ping_log = f"Probe Error: {e}", f"Error: {e}"
        steps.append(_step(
            "P8. ICMP 验证 (ICMP Validation)", "success" if icmp_ok else "failed",
            f"ICMP 探测成功：目标主机 {target_ip} Ping 响应正常 ({icmp_detail})，共执行 {len(icmp_attempts)} 轮实时验证。" if icmp_ok else f"ICMP 验证失败：Ping 探测未收到响应 ({icmp_detail})。已以源设备 {source_ip} 的设备侧探测结果为准，不能用历史路由/ARP 记录判定目标当前可达。",
            (ping_log or f"Ping to {target_ip} -> {'Success' if icmp_ok else 'Failed'} ({icmp_detail})") + f"\nProbe attempts: {json.dumps(icmp_attempts, ensure_ascii=False)}",
            probe_attempts=icmp_attempts, snapshot=_snapshot_meta(run_id, 'live_probe', icmp_attempts[-1].get('collected_at') if icmp_attempts else None),
        ))
    else:
        tcp_detail = ""
        try:
            probe, tcp_attempts = await _run_stabilized_probe({'target': target_ip, 'tests': ['tcp'], 'tcp_ports': [port]})
            tlist = probe.get('tests', {}).get('tcp', [])
            tcp_ok = bool(tlist and tlist[0].get('success'))
            tcp_detail = tlist[0].get('detail', 'Connection timed out') if tlist else 'Connection timed out'
            if tcp_ok and tlist:
                final_latency = tlist[0].get('latency_ms')
        except Exception as e:
            tcp_detail = f"Probe Error: {e}"
        steps.append(_step(
            f"P8. {protocol} 验证 ({protocol} Validation)", "success" if tcp_ok else "failed",
            f"{protocol} 探测成功：已顺利完成与目标 {target_ip}:{port} 的连接建立，共执行 {len(tcp_attempts)} 轮实时验证。" if tcp_ok else f"{protocol} 验证失败：未能建立 {protocol} 连接 ({tcp_detail})。当前探测未收到响应，不能据此判断物理链路正常。",
            f"{protocol} Probe to {target_ip}:{port} -> {'Success' if tcp_ok else f'Failed ({tcp_detail})'}\nProbe attempts: {json.dumps(tcp_attempts, ensure_ascii=False)}",
            probe_attempts=tcp_attempts, snapshot=_snapshot_meta(run_id, 'live_probe', tcp_attempts[-1].get('collected_at') if tcp_attempts else None),
        ))
    if endpoint_state.get('state') == 'down':
        hops, trace_conclusion = _mark_endpoint_down(hops, target_ip, endpoint_state), "interrupted"
    has_success = bool(icmp_ok if proto_up == 'ICMP' else tcp_ok)
    if not has_success and hops:
        th = next((h for h in reversed(hops) if str(h.get('ip') or '').strip() == target_ip.strip()), None)
        if th:
            th.update({'status': 'timeout', 'detail': f"当前 {proto_up} 探测未收到响应；控制平面路径或历史 ARP/MAC 命中不代表目标端当前可达。"})
    pw = diag_context.get("perf_warning")
    steps.append(_step(
        "P8.5. 性能分析 (Performance Analysis)",
        'success' if pw is False else 'warning',
        "端口性能校验警告：路径接口存在错包、丢包或 CPU 过载。" if pw is True else ("性能校验完成：已采集接口计数器和 CPU 证据，未发现设定阈值异常。" if pw is False else "性能状态未知：未采集到完整的实时接口计数器或设备负载证据。"),
        diag_context.get("perf_logs") or "No live performance evidence collected.",
    ))
    ev_quality = _derive_evidence_quality(diag_context, path_if_ev, return_path_status=return_path_status)
    ev_gaps = ev_quality['gaps']
    endpoint_down = endpoint_state.get("state") == "down"
    p3_missing, p4_missing = steps[3].get('status') == 'warning', steps[4].get('status') == 'warning'
    p3_ev = "P3 ARP：缺失/未知（不作为当前二层正常结论）" if p3_missing else "P3 ARP：已获取或对远程目标不适用"
    p4_ev = "P4 MAC：未完成精确定位" if p4_missing else "P4 MAC：已执行定位或对远程目标不适用"
    confidence, evidence = "95%", []
    if endpoint_down:
        confidence = "99%"
        evidence = ["P5 路由递归仅证明控制平面存在路径", f"最后一跳 {endpoint_state.get('device_name') or endpoint_state.get('device_id') or '最后一跳接入交换机'} {endpoint_state.get('interface_name') or '接入端口'} 已通过实时 TextFSM 接口快照确认 DOWN", f"P8 {protocol} 探测失败"]
    elif trace_conclusion == "reachable" and has_success:
        evidence = [p3_ev, p4_ev, "P5 路由递归路径可达", f"P8 {protocol} 探测当前实时探测正常"]
    elif trace_conclusion == "reachable":
        confidence = "90%"
        evidence = ["P5 路由递归仅提供控制面路径线索，不能证明当前数据面连通", f"P8 {protocol} 探测未收到响应（以源设备实时探测结果为准）", "应优先核查最后一跳接口、上下联链路及 VLAN/Trunk 状态"]
    elif cef_ok is False:
        evidence = ["P5.5 FIB 验证控制面与 ASIC 转发项失配 (硬件路由黑洞)"]
    elif trace_conclusion == "interrupted":
        confidence = "97%"
        evidence = ["P5 路由中间节点超时丢包 / 无回程路由", p3_ev, p4_ev]
    ev_conflicts: list[str] = []
    if has_success and (endpoint_down or if_down):
        ev_conflicts.append('P8 当前实时探测成功，但 P4.5 实时接口状态发现 DOWN；需要核对目标 IP 到接口的绑定关系。')
    if has_success and trace_conclusion != 'reachable':
        ev_conflicts.append('P8 当前实时探测成功，但 P5 路径递归未得出可达结论；不能把任一历史结果单独作为根因。')
    if has_success and is_direct_subnet and p3_missing:
        ev_conflicts.append('直连网段的 P3 ARP 未发现目标，但 P8 当前实时探测成功；ARP 采集或目标接口定位需要复核。')
    finished_at = _beijing_now_iso()
    if ev_conflicts:
        confidence = '40%'
        evidence = ev_conflicts + [f'P8 当前结果：{"成功" if has_success else "失败"}', f'P3 ARP：{"缺失/未知" if p3_missing else "已获取或不适用"}', f'P4 MAC：{"未完成" if p4_missing else "已执行或不适用"}', 'P4.5 已执行实时接口复核，冲突状态要求重新刷新关键节点后再确认。']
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
    blocked_hop = next((h for h in hops if h["status"] == "blocked"), None)
    arp_missing_hop = next((h for h in hops if h["status"] == "timeout" and "ARP Missing" in h["detail"]), None)
    diagnostic_status = 'evidence_conflict' if ev_conflicts else ('incomplete_evidence' if ev_gaps else 'confirmed')
    conclusion, interrupted_at = "interrupted", ""
    if ev_conflicts:
        interrupted_at, reason, impact = '证据一致性检查', '；'.join(ev_conflicts), '当前诊断证据互相矛盾，暂时不能确认唯一根因'
        suggestion = '请强制刷新路径设备、最后一跳接口和 ARP/MAC 后重新诊断；在冲突消除前，不执行面向主机或策略层的确定性修复。'
        repair_commands = '# Evidence conflict: refresh live interface/route/ARP/MAC evidence and rerun diagnosis.'
    elif endpoint_down:
        en, ep = endpoint_state.get('device_name') or endpoint_state.get('device_id') or '最后一跳接入交换机', endpoint_state.get('interface_name') or '接入端口'
        interrupted_at = f"{en} {ep}"
        reason = f"最后一跳接口 {interrupted_at} 当前为 DOWN（admin={endpoint_state.get('admin_status', 'unknown')}, oper={endpoint_state.get('oper_status', 'unknown')}）。此前的 ARP/MAC/拓扑记录属于定位线索，不能证明当前物理链路正常。"
        impact, suggestion = f"目标 {target_ip} 的 {proto_up} 探测被最后一跳接入端口阻断", f"请登录 {en} 检查 {ep}，确认是否误执行 shutdown，并恢复接口后重新执行诊断。"
        repair_commands = f"interface {ep}\nundo shutdown  # Huawei VRP\nno shutdown    # Cisco/H3C"
    elif if_down:
        fi = if_down[0]
        en, ep = fi.get('device_name') or fi.get('device_id') or '路径设备', fi.get('interface_name') or '出接口'
        interrupted_at, reason = f"{en} {ep}", f"P4.5 实时接口验证确认 {en} {ep} 当前 DOWN；该实时结果优先于历史路由、ARP 和拓扑记录。"
        impact, suggestion = f"路径在 {interrupted_at} 处无法继续转发", f"请登录 {en} 检查 {ep} 的 admin/oper 状态、对端接口、VLAN/Trunk 和接口告警，恢复后重新执行三轮验证。"
        repair_commands = f"interface {ep}\ndisplay interface {ep}\nundo shutdown  # Huawei VRP\nno shutdown    # Cisco/H3C"
    elif blocked_hop:
        interrupted_at, reason = blocked_hop["device_name"], f"在路径节点 {blocked_hop['device_name']} 处路由不可达 ({blocked_hop['detail']})"
        impact = f"无法对目标主机 {target_ip} 进行 Ping 探测" if proto_up == 'ICMP' else f"无法访问 {target_ip} 的 {port} 端口服务"
        suggestion = f"请登录设备 {interrupted_at}，检查路由表配置，确保拥有到达目标网段 {target_ip} 的有效静态或动态路由条目。"
        repair_commands = f"configure terminal\n ip route {target_ip} 255.255.255.255 <下一跳地址>\n end\n write memory"
    elif not has_success:
        lh = next((h for h in reversed(hops) if h.get("device_name")), None)
        en = endpoint_state.get('device_name') or (lh or {}).get('device_name') or '最后一跳接入链路'
        ep = endpoint_state.get('interface_name') or (lh or {}).get('interface_name') or '接入接口'
        interrupted_at = f"{en} {ep}" if ep else en
        reason = (f"P8 源设备侧 ICMP 探测未收到 {target_ip} 的响应（100% 丢包或超时）。" if proto_up == 'ICMP' else f"P8 源设备侧 {protocol} {port} 探测未建立连接。") + "P5 路由递归及 ARP/MAC 记录只能作为控制面定位线索，不能覆盖当前数据面失败结果。"
        impact = f"目标 {target_ip} 当前不可达，ICMP 探测失败" if proto_up == 'ICMP' else f"目标 {target_ip}:{port} 当前不可达或服务未响应"
        if arp_missing_hop:
            reason += f" 最后一跳未发现目标主机 {target_ip} 的实时 ARP 记录。"
        if cef_ok is False:
            reason += " 同时，P5.5 实时证据显示控制面路由与 FIB/CEF 转发表不一致。"
        suggestion = f"1. 先登录最后一跳设备 {en}，检查 {ep} 的 admin/oper 状态，确认没有误执行 shutdown；\n2. 检查该接口上下联、VLAN/Trunk、MAC/ARP 学习及链路告警，恢复链路后重新执行诊断；\n3. 只有确认链路恢复且探测仍失败时，再检查目标主机防火墙或应用端口监听。"
        repair_commands = f"# 请先在最后一跳设备核对接口状态\ninterface {ep}\ndisplay interface {ep}\nundo shutdown  # Huawei VRP\nno shutdown    # Cisco/H3C"
    elif arp_missing_hop:
        interrupted_at, reason, impact = "直连网段", f"最后一跳路由网关成功转发，但直连网络中未发现目标主机 {target_ip} 的 ARP 记录", "由于目标主机未开机或网络断开，导致业务无法连通"
        suggestion = f"1. 请检查目标主机 {target_ip} 是否已开机，网卡是否启用，IP 地址配置是否正确。\n2. 检查直连交换机/路由器接口的 VLAN 和 Trunk 配置，确保广播包可正常传输。"
        repair_commands = "# 建议检查直连交换机接口配置：\ninterface <interface_name>\n switchport access vlan <vlan_id>\n no shutdown"
    elif trace_conclusion == "reachable":
        conclusion, reason = "reachable", "P8 当前源设备实时探测成功；P5 路径递归未发现实时阻断。" + (" P3 未获取目标 ARP，当前仅作为未知/辅助证据，不能表述为 ARP 正常。" if p3_missing else "")
        impact, suggestion, repair_commands = "物理及逻辑网络已连通", "当前实时探测可达；若业务仍异常，请结合目标端口、应用层响应和策略日志继续核查，不把历史 ARP/MAC 快照作为当前结论。", "# 链路状态完好，无需配置修复建议。"
    else:
        interrupted_at, reason = "网络核心网关", "路径递归跟踪未完成，或中间跳超时"
        impact = f"无法对目标主机 {target_ip} 进行 Ping 探测" if proto_up == 'ICMP' else f"无法访问 {target_ip} 的 {port} 端口服务"
        suggestion, repair_commands = "请根据第 5 步路径跟踪日志排查中间节点的可达性和配置。", "# 无法自动给出具体修复建议，请结合跟踪日志排障。"
    if final_latency is not None and hops:
        hops[-1]['rtt_ms'] = [final_latency]
    return {
        "success": True, "timestamp": _beijing_now_iso(), "diagnosis_run_id": run_id,
        "snapshot": {
            "run_id": run_id, "started_at": started_at, "finished_at": _beijing_now_iso(),
            "primary_sources": {"probe": "live_probe", "interfaces": "live_textfsm", "route": "live_cli" if diag_context.get('force_live_route') else "route_cache", "arp": "live_cli" if source_dev_id else "unknown", "return_path": "live_cli" if return_path_status == 'collected' else "unknown"},
            "route_cache_hits": diag_context.get('route_cache_hits', 0), "command_cache_hits": diag_context.get('command_cache_hits', 0),
            "evidence_conflicts": ev_conflicts, "evidence_gaps": ev_gaps, "is_cached": False,
        },
        "source_ip": source_ip, "target_ip": target_ip, "port": port, "protocol": protocol, "steps": steps, "hops": hops,
        "forward_path": {"status": "collected" if trace_success else "failed", "conclusion": trace_conclusion, "hops": hops, "log": trace_log},
        "return_path": {"status": return_path_status, "conclusion": return_trace_conclusion, "hops": return_hops, "reason": return_path_reason, "log": return_trace_log, "source_device": {"id": target_managed_device.get('id'), "hostname": target_managed_device.get('hostname')} if target_managed_device else None},
        "report": {
            "conclusion": conclusion, "interrupted_at": interrupted_at if conclusion == "interrupted" else "",
            "reason": reason, "impact": impact, "suggestion": suggestion, "confidence": confidence, "evidence": evidence,
            "diagnostic_status": diagnostic_status, "evidence_conflicts": ev_conflicts, "evidence_gaps": ev_gaps,
            "evidence_quality": ev_quality, "acl_evidence": diag_context.get('acl_evidence', []),
            "interface_states": diag_context.get('path_interface_states', []),
            "probe_attempts": icmp_attempts if proto_up == 'ICMP' else tcp_attempts, "repair_commands": repair_commands,
        },
    }
