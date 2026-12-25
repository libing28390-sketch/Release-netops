import json
import logging
import math
import platform
import re
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any
import asyncio
from database import get_db_connection, fetch_interface_data
from database.core import execute_values_batch
from core.interface_utils import normalize_interface_name
from services.device_health_service import evaluate_device_health, _build_open_alert_stats
from services.network_access_limiter import limited_connect_handler
from core.config import settings
from core.subprocess_utils import run_console_command
from core.textfsm import parse_with_textfsm
from core.analysis import analyze_device_inspection, summarize_run_analysis, correlate_risk_patterns
from core.exception_classifier import make_finding
logger = logging.getLogger(__name__)
_BEIJING_TZ = timezone(timedelta(hours=8))
_MAX_CONCURRENT = max(1, int(getattr(settings, 'NETWORK_INSPECTION_CONCURRENCY', 10)))
_SSH_CONNECT_TIMEOUT = 15
_SSH_COMMAND_TIMEOUT = 30
_RAW_OUTPUTS_MAX_BYTES = 10 * 1024 * 1024
_TRUNCATE_SUFFIX = '\n... [TRUNCATED: 输出过大] ...'

def _truncate_raw_outputs_json(safe_raw_outputs: dict[str, str], max_bytes: int) -> tuple[str, bool]:
    raw_json = json.dumps(safe_raw_outputs, ensure_ascii=False)
    if len(raw_json.encode('utf-8')) <= max_bytes:
        return raw_json, False
    work = {k: str(v) for k, v in safe_raw_outputs.items() if len(json.dumps({k: ''}, ensure_ascii=False).encode('utf-8')) <= max_bytes}
    def _enc_len(obj: dict[str, str]) -> int:
        return len(json.dumps(obj, ensure_ascii=False).encode('utf-8'))
    while work and _enc_len(work) > max_bytes:
        longest_cmd = max(work.keys(), key=lambda k: len(json.dumps(work[k], ensure_ascii=False).encode('utf-8')))
        val = work[longest_cmd]
        if not val:
            work.pop(longest_cmd, None)
            continue
        base_val = val[:-len(_TRUNCATE_SUFFIX)] if val.endswith(_TRUNCATE_SUFFIX) else val
        others_bytes = _enc_len({**work, longest_cmd: ''})
        avail_for_val = max_bytes - others_bytes
        if avail_for_val <= 0:
            work[longest_cmd] = ''
            continue
        suffix = _TRUNCATE_SUFFIX if len(json.dumps(_TRUNCATE_SUFFIX, ensure_ascii=False).encode('utf-8')) - 2 <= avail_for_val else ''
        lo, hi, best = 0, len(base_val), ''
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = base_val[:mid] + suffix
            if len(json.dumps(cand, ensure_ascii=False).encode('utf-8')) - 2 <= avail_for_val:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        if len(best) >= len(val):
            best = base_val[:max(0, len(base_val) // 2)] + (suffix if len(base_val) > 1 else '')
            if len(best) >= len(val):
                best = ''
        work[longest_cmd] = best
    return json.dumps(work, ensure_ascii=False), True
_CORR_RULES_CACHE: dict[str, Any] = {'rules': None, 'ts': 0.0}
_CORR_RULES_TTL = 60.0
_NETWORK_PLATFORMS = {'cisco_ios', 'cisco_xe', 'cisco_nxos', 'cisco_xr', 'cisco_asa', 'cisco_ftd', 'huawei_vrp', 'huawei_vrpv8', 'huawei', 'h3c_comware', 'juniper_junos', 'juniper', 'arista_eos', 'paloalto_panos', 'fortinet', 'checkpoint_gaia', 'hillstone_stoneos', 'ruijie_os', 'ruijie_rgos', 'zte_zxros', 'raisecom_ros', 'maipu'}
_SERVER_PLATFORMS = {'linux', 'ubuntu', 'centos', 'debian', 'redhat', 'Linux'}

def _beijing_now_iso() -> str:
    return datetime.now(_BEIJING_TZ).isoformat(timespec='seconds')

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _ping_device(ip: str, count: int=3, timeout: int=2) -> dict[str, Any]:
    is_win = platform.system().lower() == 'windows'
    cmd = ['ping', '-n' if is_win else '-c', str(count), '-w' if is_win else '-W', str(timeout * (1000 if is_win else 1)), ip]
    try:
        proc = run_console_command(cmd, timeout=count * timeout + 5)
        output = proc.stdout + proc.stderr
        loss_match = re.search('(\\d+)%\\s*(loss|丢失|packet loss)', output, re.I)
        loss_pct = int(loss_match.group(1)) if loss_match else 100
        rtt_avg = None
        if is_win:
            m = re.search('(Average|平均)\\s*=\\s*(\\d+)\\s*ms', output, re.I)
            if m:
                rtt_avg = float(m.group(2))
        else:
            m = re.search('([\\d.]+)/([\\d.]+)/([\\d.]+)/([\\d.]+)\\s*ms', output)
            if m:
                rtt_avg = float(m.group(2))
        return {'success': loss_pct < 100, 'latency_ms': rtt_avg, 'loss_percent': loss_pct}
    except Exception:
        return {'success': False, 'latency_ms': None, 'loss_percent': 100}

def _check_ssh(ip: str, port: int=22, timeout: int=3) -> dict[str, Any]:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            start = time.monotonic()
            result_code = s.connect_ex((ip, port))
            elapsed = round((time.monotonic() - start) * 1000, 1)
        return {'success': result_code == 0, 'latency_ms': elapsed, 'error': '' if result_code == 0 else f'errno={result_code}'}
    except socket.timeout:
        return {'success': False, 'latency_ms': None, 'error': 'connection timed out'}
    except Exception as exc:
        return {'success': False, 'latency_ms': None, 'error': str(exc)}

def _execute_shell_script(ip: str, script_content: str, device: dict) -> str:
    import paramiko
    import socket as _socket
    from services.vault_service import resolve_device_credentials
    try:
        creds = resolve_device_credentials(device)
        username = creds.get('normal_username') or ''
        password = creds.get('normal_password') or ''
        port = int(device.get('management_port') or device.get('port') or 22)
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        from drivers.ssh_compat import build_paramiko_compatibility_kwargs
        ssh.connect(ip, port=port, username=username, password=password, timeout=10, **build_paramiko_compatibility_kwargs(device.get('ssh_algorithm_profile')))
        try:
            stdin, stdout, stderr = ssh.exec_command(script_content, timeout=_SSH_COMMAND_TIMEOUT)
            output = stdout.read().decode('utf-8', errors='ignore').strip()
            err_output = stderr.read().decode('utf-8', errors='ignore').strip()
            exit_status = stdout.channel.recv_exit_status()
        finally:
            ssh.close()
        if exit_status != 0:
            return f'ERROR: 脚本进程退出状态 {exit_status}'
        if not output and err_output:
            return f'ERROR: {err_output}'
        return output
    except _socket.timeout:
        return f'ERROR: 脚本执行超时（>{_SSH_COMMAND_TIMEOUT}s），目标主机响应缓慢或脚本阻塞'
    except Exception as e:
        return f'ERROR: {str(e)}'

def _extract_numeric_value(output: str) -> float | None:
    if not output or 'ERROR' in output:
        return None
    lines = output.split('\n')
    last_line = next((line.strip() for line in reversed(lines) if line.strip()), '')
    if re.search('(?:^|[:=])\\s*(?:NA|N/A|NOT[_ ]COLLECTED|UNAVAILABLE)(?:\\s|$)', last_line, re.IGNORECASE):
        return None
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        match = re.search('([-+]?\\d*\\.\\d+|\\d+)', line)
        if match:
            try:
                return float(match.group(1))
            except:
                continue
    return None

def _is_no_data_metric_output(output: Any) -> bool:
    lines = [line.strip() for line in str(output or '').splitlines() if line.strip()]
    if not lines:
        return True
    return bool(re.search('(?:^|[:=])\\s*(?:NA|N/A|NOT[_ ]COLLECTED|UNAVAILABLE)(?:\\s|$)', lines[-1], re.IGNORECASE))

def _netmiko_platform_type(platform: str) -> str:
    mapping = {'cisco_ios': 'cisco_ios', 'cisco_xe': 'cisco_ios', 'cisco_nxos': 'cisco_nxos', 'cisco_xr': 'cisco_xr', 'cisco_asa': 'cisco_asa', 'cisco_ftd': 'cisco_ftd', 'huawei_vrp': 'huawei', 'huawei_vrpv8': 'huawei_vrpv8', 'huawei': 'huawei', 'h3c_comware': 'hp_comware', 'h3c_comware_v3': 'hp_comware', 'juniper_junos': 'juniper_junos', 'juniper': 'juniper_junos', 'arista_eos': 'arista_eos', 'paloalto_panos': 'paloalto_panos', 'fortinet': 'fortinet', 'checkpoint_gaia': 'checkpoint_gaia', 'hillstone_stoneos': 'hillstone_stoneos', 'ruijie_os': 'ruijie_os', 'ruijie_rgos': 'ruijie_os', 'zte_zxros': 'zte_zxros', 'raisecom_ros': 'raisecom_ros', 'maipu': 'maipu', 'dptech': 'dptech_ios', 'dptech_ios': 'dptech_ios', 'dptech_conplat': 'dptech_ios', 'dptech_conplat_fw': 'dptech_ios'}
    return mapping.get(platform, 'cisco_ios')

def _netmiko_collect(device: dict[str, Any], commands: list[str], use_admin_creds: bool=False) -> dict[str, str]:
    from netmiko import ConnectHandler, NetmikoTimeoutException, NetmikoAuthenticationException
    from drivers.ssh_compat import build_netmiko_compatibility_kwargs
    from services.vault_service import resolve_device_credentials
    registry_outputs: dict[str, str] = {}
    remaining_commands = list(commands)
    if device.get('platform_profile_id'):
        from services.platform_registry_service import execute_platform_action, resolve_device_action_code
        registry_user = {'id': f"inspection:{device.get('id') or 'unknown'}", 'username': 'inspection-collector', 'role': 'Administrator' if use_admin_creds else 'Operator', 'tenant_id': device.get('tenant_id') or ''}
        remaining_commands = []
        for command in commands:
            action_code = resolve_device_action_code(str(device.get('id') or ''), command)
            if not action_code:
                registry_outputs[command] = '__ERROR__: platform_registry: UNSUPPORTED_ACTION: command is not mapped by the published release'
                continue
            try:
                action_result = execute_platform_action(str(device['id']), action_code, user=registry_user, include_raw_output=True)
                if action_result.get('success'):
                    registry_outputs[command] = str(action_result.get('raw_output') or '')
                else:
                    registry_outputs[command] = f"__ERROR__: {action_result.get('error_code') or 'ACTION_FAILED'}: {action_result.get('error') or 'Platform action failed'}"
            except Exception as exc:
                registry_outputs[command] = f'__ERROR__: platform_registry: {exc}'
    if not remaining_commands:
        return registry_outputs
    platform = (device.get('platform') or 'cisco_ios').lower()
    is_slow = platform in {'huawei_vrp', 'huawei_vrpv8', 'h3c_comware', 'raisecom_ros'}
    creds = resolve_device_credentials(device)
    if use_admin_creds:
        username = creds.get('admin_username') or ''
        password = creds.get('admin_password') or ''
    else:
        username = creds.get('normal_username') or ''
        password = creds.get('normal_password') or ''
    params = {'device_type': _netmiko_platform_type(platform), 'host': device.get('ip_address'), 'username': username, 'password': password, 'port': int(device.get('port') or device.get('management_port') or 22), 'timeout': _SSH_CONNECT_TIMEOUT, 'session_timeout': 60, 'fast_cli': not is_slow, 'global_delay_factor': 1.5 if is_slow else 0.5, 'blocking_timeout': 30}
    params.update(build_netmiko_compatibility_kwargs(profile=device.get('ssh_algorithm_profile')))
    secret = creds.get('enable_password') or ''
    if secret:
        params['secret'] = secret
    results: dict[str, str] = {}
    try:
        with limited_connect_handler(device, ConnectHandler, **params) as conn:
            if params['device_type'] in ('cisco_ios', 'cisco_nxos', 'cisco_xr', 'cisco_asa'):
                try:
                    prompt = conn.find_prompt()
                    if prompt.strip().endswith('>'):
                        try:
                            conn.enable()
                        except Exception as en_err:
                            results['__ENABLE_FAILED__'] = str(en_err)
                            logger.warning(f"[Inspection] Enable mode failed for {device.get('hostname') or device.get('ip_address')}: {en_err}. Continuing with user exec mode — some show commands may be denied. If you need full access, configure either 'enable secret' or 'aaa authentication enable default none' on the device.")
                except Exception as prompt_err:
                    logger.debug(f'[Inspection] find_prompt failed, trying blind enable(): {prompt_err}')
                    try:
                        conn.enable()
                    except Exception as en_err:
                        results['__ENABLE_FAILED__'] = str(en_err)
            for cmd in remaining_commands:
                try:
                    output = conn.send_command(cmd, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=_SSH_COMMAND_TIMEOUT)
                    results[cmd] = output
                except Exception as ce:
                    results[cmd] = f'__ERROR__: {ce}'
    except NetmikoAuthenticationException as e:
        raise RuntimeError(f'SSH 认证失败: {e}') from e
    except NetmikoTimeoutException as e:
        raise RuntimeError(f'SSH 连接超时: {e}') from e
    except Exception as e:
        raise RuntimeError(f'SSH 连接失败: {e}') from e
    return {**registry_outputs, **results}

def _apply_parse_filter(records: list[dict], parse_filter_json: str) -> list[dict]:
    if not parse_filter_json or not records:
        return records
    try:
        cond = json.loads(parse_filter_json)
    except Exception:
        return records
    field = cond.get('field') or ''
    op = cond.get('op') or '=='
    value = cond.get('value')
    def _match(row: dict) -> bool:
        rv = row.get(field)
        if op == '==':
            return str(rv) == str(value)
        if op == '!=':
            return str(rv) != str(value)
        if op == 'in':
            return str(rv) in (value or [])
        if op == 'not_in':
            return str(rv) not in (value or [])
        if op == 'not_numeric':
            try:
                float(str(rv))
                return False
            except Exception:
                return True
        if op in ('>', '<', '>=', '<='):
            try:
                rvn = float(rv)
                vn = float(value)
            except Exception:
                return False
            return {'>': rvn > vn, '<': rvn < vn, '>=': rvn >= vn, '<=': rvn <= vn}[op]
        return True
    return [r for r in records if _match(r)]

def _extract_item_value(item: dict, raw_outputs: dict[str, str]) -> tuple[Any, str]:
    command = item.get('command') or ''
    parse_type = (item.get('parse_type') or 'numeric').lower()
    parse_field = item.get('parse_field') or ''
    parse_filter = item.get('parse_filter') or ''
    textfsm_template = item.get('textfsm_template') or ''
    fallback_regex = item.get('fallback_regex') or ''
    platform_vendor = (item.get('vendor') or '').lower()
    raw = raw_outputs.get(command)
    if raw is None:
        for k, v in raw_outputs.items():
            if k.strip().lower() == command.strip().lower():
                raw = v
                break
    if raw is None:
        return (None, f'未采集到命令输出: {command}')
    raw_str = str(raw)
    if raw_str.startswith('__ERROR__'):
        err_detail = raw_str[len('__ERROR__:'):].strip() if raw_str.startswith('__ERROR__:') else raw_str[len('__ERROR__'):].strip()
        return (None, f'命令执行失败: {err_detail}')
    if '% Invalid input detected' in raw_str:
        return (None, '命令不存在或设备不支持该命令')
    if '% Authorization failed' in raw_str:
        return (None, '命令执行权限不足，请检查账号授权级别')
    if '--More--' in raw_str:
        return (None, '命令输出分页符未清除，请检查终端分页配置')
    if str(item.get('check_key') or '').casefold() == 'cisco_ios_snmp_community':
        community_rows = re.findall('^\\s*Community\\s+name\\s*:\\s*([^\\r\\n]*)$', raw_str, re.MULTILINE | re.IGNORECASE)
        if not community_rows:
            return (None, 'SNMP community 输出解析失败：未包含 Community name 条目')
        insecure_names = {'', 'public', 'private', 'netops'}
        community_names = []
        for row in community_rows:
            value = row.strip()
            first_token = value.split()[0].rstrip(',;') if value else ''
            community_names.append(first_token.casefold())
        return ('unsafe' if any((name in insecure_names for name in community_names)) else 'safe', '')
    records: list[dict] = []
    template_found = True
    parse_state_error: str = ''
    if parse_type == 'count' and fallback_regex:
        try:
            matches = list(re.finditer(fallback_regex, raw_str, re.MULTILINE | re.IGNORECASE))
        except re.error as exc:
            return (None, f'Count fallback regex is invalid: {exc}')
        if matches:
            return (len(matches), '')
        if not raw_str.strip():
            return (0, '')
    if textfsm_template or platform_vendor:
        try:
            records = parse_with_textfsm(platform_vendor or 'cisco_ios', command, raw) or []
        except Exception as e:
            parse_state_error = str(e)
            logger.debug(f'TextFSM parse error for {textfsm_template}: {e}')
    if not records and fallback_regex and (parse_type in ('numeric', 'status')):
        m = re.search(fallback_regex, raw, re.MULTILINE)
        if m:
            val = m.group(1) if m.groups() else m.group(0)
            if parse_type == 'numeric':
                try:
                    return (float(val), '')
                except Exception:
                    return (None, f"字段值 '{val}' 无法转换为数字")
            return (val, '')
    if not records and str(item.get('method') or '').upper() == 'SHELL':
        check_key = item.get('check_key') or ''
        m_key = re.search(rf"^\s*{re.escape(check_key)}\s*:\s*(.*?)\s*$", raw_str, re.IGNORECASE | re.MULTILINE)
        if m_key:
            val = m_key.group(1).strip()
            if re.fullmatch(r"(?:NA|N/A|NOT[_ ]COLLECTED|UNAVAILABLE)", val, re.IGNORECASE):
                return None, '指标未采集'
            if parse_type == 'numeric':
                m_num = re.search(r"([-+]?\d*\.\d+|\d+)", val)
                if m_num:
                    return float(m_num.group(1)), ''
                return None, f"字段值 '{val}' 无法转换为数字"
            return val, ''
        lines = [line.strip() for line in raw_str.splitlines() if line.strip()]
        if lines:
            val = lines[-1]
            if re.search(r"(?:^|[:=])\s*(?:NA|N/A|NOT[_ ]COLLECTED|UNAVAILABLE)(?:\s|$)", val, re.IGNORECASE):
                return None, '指标未采集'
            if parse_type == 'numeric':
                m_num = re.search(r"([-+]?\d*\.\d+|\d+)", val)
                if m_num:
                    return float(m_num.group(1)), ''
                if '--- METRICS ---' in raw_str:
                    return None, '指标未采集'
                return None, f"字段值 '{val}' 无法转换为数字"
            if '--- METRICS ---' in raw_str:
                return None, '指标未采集'
            return val, ''
        return None, '指标未采集'
    if not records:
        if parse_state_error:
            return (None, f'TextFSM 解析异常: {parse_state_error}')
        try:
            from core.textfsm import _find_template
            tpl = _find_template(platform_vendor or 'cisco_ios', command)
            if tpl is None:
                return (None, f"未找到 {platform_vendor or 'cisco_ios'}/{command} 的解析模板")
        except Exception:
            pass
        return (None, 'TextFSM 解析结果为空，输出格式可能与模板不匹配')
    if parse_filter:
        records = _apply_parse_filter(records, parse_filter)
    if parse_type == 'count':
        return (len(records), '')
    if parse_type in ('numeric', 'diff'):
        if not records:
            return (None, 'TextFSM 解析结果为空，输出格式可能与模板不匹配')
        first = records[0]
        if parse_field and parse_field not in first:
            return (None, f'解析字段 {parse_field} 在结果中不存在')
        raw_val = first.get(parse_field) if parse_field else None
        if raw_val is None or raw_val == '':
            return (None, f'解析字段 {parse_field} 在结果中不存在')
        try:
            return (float(str(raw_val).strip().rstrip('%')), '')
        except Exception:
            return (None, f"字段值 '{raw_val}' 无法转换为数字")
    if records and parse_field:
        if parse_field not in records[0]:
            return (None, f'解析字段 {parse_field} 在结果中不存在')
        return (records[0].get(parse_field), '')
    return (str(records[0]) if records else None, '')

def _get_last_metric_value(device_id: str, check_key: str) -> float | None:
    if not device_id:
        return None
    conn = get_db_connection()
    try:
        rows = conn.execute('SELECT metrics_json FROM inspection_results WHERE device_id=? AND metrics_json IS NOT NULL AND metrics_json != ? ORDER BY checked_at DESC LIMIT 5', (device_id, '{}')).fetchall()
        for row in rows:
            try:
                metrics = json.loads(row['metrics_json'] or '{}')
            except Exception:
                continue
            val = metrics.get(check_key)
            if val is None:
                continue
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    except Exception:
        return None
    finally:
        conn.close()
    return None

def _get_last_metrics_dict(device_id: str) -> dict | None:
    if not device_id:
        return None
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT metrics_json FROM inspection_results WHERE device_id=? AND metrics_json IS NOT NULL AND metrics_json != ? ORDER BY checked_at DESC LIMIT 1', (device_id, '{}')).fetchone()
        if row:
            return json.loads(row['metrics_json'] or '{}')
    except Exception:
        pass
    finally:
        conn.close()
    return None

def _inspection_routing_protocol(item: dict) -> str | None:
    check_key = str(item.get('check_key') or '').casefold()
    tokens = set(re.split('[^a-z0-9]+', check_key))
    if 'bgp' in tokens and tokens.intersection({'neighbor', 'peer', 'down', 'adjacency'}):
        return 'bgp'
    if 'ospf' in tokens and tokens.intersection({'neighbor', 'peer', 'down', 'adjacency'}):
        return 'ospf'
    return None

def _routing_neighbor_is_healthy(state: str, protocol: str) -> bool:
    if protocol == 'bgp':
        return state in {'established', 'up'}
    return state in {'full', 'two_way', 'twoway', '2way', 'up'} or state.startswith(('full_', 'two_way_'))

def _routing_neighbor_state_snapshot(records: list[dict], protocol: str) -> tuple[int, dict[str, str], str]:
    allowed_states = {'idle', 'connect', 'active', 'opensent', 'openconfirm', 'established', 'up'} if protocol == 'bgp' else {'down', 'attempt', 'init', 'two_way', 'twoway', '2way', 'exchange_start', 'exchange', 'loading', 'full', 'up'}
    peer_states: dict[str, str] = {}
    for record in records:
        if protocol == 'bgp':
            peer = str(record.get('neighbor_ip') or record.get('peer_ip') or record.get('bgp_neigh') or record.get('neighbor') or '').strip()
        else:
            peer_id = str(record.get('router_id') or record.get('neighbor_id') or record.get('neighbor_ip') or record.get('address') or '').strip()
            interface = str(record.get('interface') or record.get('if_index') or '').strip()
            peer = f'{peer_id}@{interface}' if interface else peer_id
        raw_state = record.get('state') or record.get('state_pfxrcd') or record.get('status') or record.get('up_down') or ''
        state = re.sub('[^a-z0-9]+', '_', str(raw_state).strip().casefold()).strip('_')
        if protocol == 'bgp' and state.isdigit():
            state = 'established'
        if not peer:
            return (0, {}, f'{protocol.upper()} SNMP neighbor row has no peer identity')
        if protocol == 'bgp' and str(record.get('admin_status') or '').casefold() == 'stopped':
            state = 'idle'
        if state not in allowed_states and (not (protocol == 'ospf' and state.startswith(('full_', 'two_way_')))):
            return (0, {}, f'{protocol.upper()} SNMP neighbor row has an unknown state')
        if peer in peer_states:
            return (0, {}, f'{protocol.upper()} SNMP neighbor table contains duplicate peers')
        peer_states[peer] = state
    down_count = sum((1 for state in peer_states.values() if not _routing_neighbor_is_healthy(state, protocol)))
    return (down_count, peer_states, '')

def _record_routing_neighbor_state_changes(item: dict, peer_states: dict[str, str], previous_metrics: dict, metrics: dict, findings: list[dict]) -> int:
    check_key = str(item.get('check_key') or '')
    state_key = f'{check_key}_neighbor_states'
    previous = previous_metrics.get(state_key)
    previous_states = previous if isinstance(previous, dict) else {}
    current_states = dict(peer_states)
    for peer, old_state in previous_states.items():
        if peer not in current_states:
            current_states[str(peer)] = 'missing'
    metrics[state_key] = current_states
    if not isinstance(previous, dict):
        return 0
    changes = 0
    protocol = _inspection_routing_protocol(item) or 'routing'
    name = item.get('name_zh') or item.get('name') or check_key
    for peer, current_state in current_states.items():
        old_state = str(previous_states.get(peer) or '').strip().casefold()
        if not old_state or old_state == str(current_state).casefold():
            continue
        changes += 1
        is_down = current_state == 'missing' or not _routing_neighbor_is_healthy(str(current_state), protocol)
        direction = '状态异常' if is_down else '状态恢复'
        findings.append(make_finding('data_error' if is_down else 'data_change', f'{name} 邻居 {peer} 状态变化: {old_state} → {current_state}（{direction}）', severity='warning' if is_down else 'info'))
    metrics[check_key] = sum((1 for state in current_states.values() if not _routing_neighbor_is_healthy(str(state), protocol)))
    return changes

def _extract_snmp_item_value(item: dict, snmp_metrics: dict, snmp_interfaces: list[dict]) -> tuple[Any, str]:
    check_key = (item.get('check_key') or '').lower()
    if check_key.endswith('_cpu') or check_key.endswith('cpu'):
        val = snmp_metrics.get('cpu_usage')
        if val is None:
            return (None, 'SNMP 采集 CPU 利用率失败或设备不支持')
        return (float(val), '')
    if check_key.endswith('_mem') or check_key.endswith('memory') or check_key.endswith('_memory'):
        val = snmp_metrics.get('memory_usage')
        if val is None:
            return (None, 'SNMP 采集内存利用率失败或设备不支持')
        return (float(val), '')
    if check_key.endswith('_temp') or check_key.endswith('temperature'):
        val = snmp_metrics.get('temp')
        if val is None:
            return (None, 'SNMP 采集温度失败或设备不支持')
        return (float(val), '')
    if check_key.endswith('_fan'):
        val = snmp_metrics.get('fan_status')
        if val is None:
            return (None, 'SNMP 采集风扇状态失败或设备不支持')
        return (val, '')
    if check_key.endswith('_psu'):
        val = snmp_metrics.get('psu_status')
        if val is None:
            return (None, 'SNMP 采集电源状态失败或设备不支持')
        return (val, '')
    if 'intf_down' in check_key or 'interface_down' in check_key:
        if not snmp_interfaces:
            return (None, snmp_metrics.get('interface_status_error') or '没有可用的完整 IF-MIB 接口状态快照')
        unknown_count = sum((1 for iface in snmp_interfaces if str(iface.get('status') or '').casefold() == 'unknown' or str(iface.get('admin_status') or '').casefold() == 'unknown'))
        if unknown_count:
            return (None, f'IF-MIB 完整快照中有 {unknown_count} 个接口状态无法判定')
        down_count = sum((1 for iface in snmp_interfaces if str(iface.get('status', '')).lower() in ('down', '2', 'notconnect') and str(iface.get('admin_status', '')).lower() not in ('down', '2')))
        return (down_count, '')
    return (None, f'未知的 SNMP 指标 check_key: {check_key}')
_INSPECTION_COMPONENT_STATE_CODES = {0: 'ok', 1: 'warning', 2: 'failed', 3: 'unknown'}
_INSPECTION_UNKNOWN_STATES = {'', 'unknown', 'unavailable', 'not_collected', 'not collected', 'n/a', 'na', 'null', 'none', '--'}
_INSPECTION_HEALTHY_STATES = {'normal', 'ok', 'up', 'true', '1', 'running', 'operational', 'ready', 'active'}
_INSPECTION_FAILURE_STATES = {'fail', 'failed', 'failure', 'error', 'down', 'offline', 'alarm', 'false', '0'}

def _normalize_inspection_status(value: Any, *, component_state: bool=False) -> str:
    if isinstance(value, bool):
        return 'ok' if value else 'failed'
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return str(value or '').strip().casefold()
        if component_state and number.is_integer() and (int(number) in _INSPECTION_COMPONENT_STATE_CODES):
            return _INSPECTION_COMPONENT_STATE_CODES[int(number)]
        if math.isfinite(number) and number.is_integer():
            return str(int(number))
        return str(value).strip().casefold()
    normalized = str(value or '').strip().casefold()
    if component_state and normalized in {'0', '1', '2', '3'}:
        return _INSPECTION_COMPONENT_STATE_CODES[int(normalized)]
    return normalized

def _classify_inspection_status(value: Any, expected_value: Any='', *, component_state: bool=False, allow_expected_substring: bool=False) -> tuple[str, str]:
    normalized = _normalize_inspection_status(value, component_state=component_state)
    if normalized in _INSPECTION_UNKNOWN_STATES:
        return ('NOT_COLLECTED', '')
    expected = _normalize_inspection_status(expected_value, component_state=component_state)
    has_expected = expected not in _INSPECTION_UNKNOWN_STATES
    if normalized == 'warning':
        return ('WARNING', 'warning')
    if normalized in {'failed', 'fail', 'failure'}:
        return ('ERROR', 'critical' if component_state else 'warning')
    if has_expected:
        matches_expected = normalized == expected if component_state else _inspection_status_matches_expected(value, expected, allow_substring=allow_expected_substring)
        if matches_expected:
            return ('SUCCESS', '')
        return ('WARNING', 'warning')
    if normalized in _INSPECTION_HEALTHY_STATES:
        return ('SUCCESS', '')
    if normalized in _INSPECTION_FAILURE_STATES:
        return ('ERROR', 'critical' if component_state else 'warning')
    return ('WARNING', 'warning')

def _inspection_status_matches_expected(value: Any, expected_value: Any, *, allow_substring: bool=False) -> bool:
    actual = _normalize_inspection_status(value)
    expected = _normalize_inspection_status(expected_value)
    if not expected or actual in _INSPECTION_UNKNOWN_STATES:
        return False
    if actual == expected:
        return True
    if not allow_substring or expected not in actual:
        return False
    prefix = actual.split(expected, 1)[0].strip()
    if prefix in {'un', 'not', 'no', 'non'} or prefix.endswith(('not', 'no', 'non')):
        return False
    return True

def _is_unavailable_snmp_snapshot_error(error: Any) -> bool:
    message = str(error or '').casefold()
    return any((marker in message for marker in ('失败或设备不支持', '没有可用的完整 if-mib 接口状态快照', 'if-mib 完整快照中有', '接口状态快照不存在或已过期', '最近一次完整接口状态快照来自 cli，不是 snmp/if-mib')))

def _inspection_threshold_is_crossed(value: Any, threshold: Any, direction: Any='above') -> bool:
    if threshold is None:
        return False
    try:
        actual_number = float(value)
        threshold_number = float(threshold)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(actual_number) or not math.isfinite(threshold_number):
        return False
    if str(direction or 'above').strip().casefold() == 'below':
        return actual_number < threshold_number
    return actual_number >= threshold_number

def _inspection_threshold_relation(direction: Any='above') -> str:
    return '低于' if str(direction or 'above').strip().casefold() == 'below' else '达到或超过'

def _load_fresh_snmp_interface_snapshot(device_id: str) -> tuple[list[dict], str]:
    try:
        from services.collection_status_service import list_collection_status
        status_rows = list_collection_status(device_id=device_id, collector='interface_status')
        snapshot = next((item for item in status_rows if item.get('collector') == 'interface_status'), None)
        if not snapshot or snapshot.get('effective_status') != 'success':
            return ([], 'IF-MIB 接口状态快照不存在或已过期，请先完成设备接口刷新')
        metadata = snapshot.get('metadata') if isinstance(snapshot.get('metadata'), dict) else {}
        if str(metadata.get('parser') or '').casefold() != 'snmp':
            return ([], '最近一次完整接口状态快照来自 CLI，不是 SNMP/IF-MIB')
        if metadata.get('complete') is not True:
            return ([], '最近一次 IF-MIB 接口状态快照未标记为完整')
        observed_from = metadata.get('snapshot_started_at')
        expected_count = int(snapshot.get('coverage_total') or 0)
        if not observed_from or expected_count <= 0:
            return ([], 'IF-MIB 接口状态快照缺少完整性标记')
        conn = get_db_connection()
        try:
            rows = conn.execute('SELECT interface_name, admin_status, oper_status, last_seen\n                   FROM interfaces WHERE device_id = ?', (device_id,)).fetchall()
        finally:
            conn.close()
        observed_at = _parse_sample_datetime(observed_from)
        if observed_at is None:
            return ([], 'IF-MIB 接口状态快照时间无效')
        by_name: dict[str, dict] = {}
        for row in rows:
            item = dict(row)
            row_seen = _parse_sample_datetime(item.get('last_seen'))
            key = normalize_interface_name(item.get('interface_name'))
            if not key or row_seen is None or row_seen < observed_at:
                continue
            current = by_name.get(key)
            if current is None or str(item.get('last_seen') or '') > str(current.get('last_seen') or ''):
                by_name[key] = item
        if len(by_name) != expected_count:
            return ([], 'IF-MIB 接口状态快照不完整，CMDB 当前行数与采集覆盖数不一致')
        return ([{'name': item.get('interface_name') or '', 'status': item.get('oper_status') or 'unknown', 'admin_status': item.get('admin_status') or 'unknown'} for item in by_name.values()], '')
    except Exception as exc:
        logger.info('SNMP interface snapshot lookup failed for %s (%s)', device_id, type(exc).__name__)
        return ([], '读取 IF-MIB 接口状态快照失败')

def _parse_sample_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        except (TypeError, ValueError):
            return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

def _collect_snmp_for_inspection(device: dict, *, include_interface_snapshot: bool=False) -> tuple[dict, list[dict]]:
    ip = device.get('ip_address') or ''
    snmp_metrics: dict = {}
    snmp_interfaces: list[dict] = []
    try:
        loop = asyncio.new_event_loop()
        try:
            from services.librenms_diagnostic_service import diagnose_librenms_hardware
            native = loop.run_until_complete(diagnose_librenms_hardware(device))
            processor_rows = native.get('processor_sensors') or []
            memory_rows = native.get('memory_pools') or []
            temperature_rows = [row for row in native.get('hardware_sensors') or [] if str(row.get('sensor_class') or '').casefold() in {'temperature', 'temp'}]
            def fresh_values(rows: list[dict]) -> list[float]:
                values: list[float] = []
                for row in rows:
                    if row.get('value_status') != 'available' or row.get('freshness') != 'fresh':
                        continue
                    value = row.get('sensor_current')
                    if isinstance(value, bool):
                        continue
                    try:
                        number = float(value)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if number == number and abs(number) != float('inf'):
                        values.append(number)
                return values
            for key, rows in (('cpu_usage', processor_rows), ('memory_usage', memory_rows), ('temp', temperature_rows)):
                if key == 'memory_usage':
                    rows = [row for row in rows if str(row.get('sensor_type') or '').casefold() == 'memory_usage_percent']
                values = fresh_values(rows)
                if values:
                    snmp_metrics[key] = max(values)
            state_codes = {0: 'ok', 1: 'warning', 2: 'failed', 3: 'unknown'}
            state_priorities = {'ok': 0, 'unknown': 1, 'warning': 2, 'failed': 3}
            status_rows = {'fan_state': [], 'power_supply_state': []}
            for row in native.get('hardware_sensors') or []:
                sensor_class = str(row.get('sensor_class') or '').casefold()
                if sensor_class not in status_rows:
                    continue
                if not row.get('active') or row.get('sensor_type') != 'component_state' or row.get('value_status') != 'available' or (row.get('freshness') != 'fresh'):
                    continue
                try:
                    state_number = float(row.get('sensor_current'))
                except (TypeError, ValueError, OverflowError):
                    continue
                if state_number == state_number and abs(state_number) != float('inf') and state_number.is_integer() and (int(state_number) in state_codes):
                    status_rows[sensor_class].append(state_codes[int(state_number)])
            for source_class, metric_name in (('fan_state', 'fan_status'), ('power_supply_state', 'psu_status')):
                values = status_rows[source_class]
                if values:
                    snmp_metrics[metric_name] = max(values, key=lambda value: state_priorities[value])
        except Exception as e:
            logger.warning('LibreNMS inspection snapshot failed for %s: %s', ip, type(e).__name__)
            snmp_metrics = {}
        finally:
            loop.close()
    except Exception as e:
        logger.warning(f'SNMP event loop creation failed for {ip}: {e}')
    snmp_interfaces: list[dict] = []
    if include_interface_snapshot:
        snmp_interfaces, interface_error = _load_fresh_snmp_interface_snapshot(str(device.get('id') or ''))
        if interface_error:
            snmp_metrics['interface_status_error'] = interface_error
    return (snmp_metrics, snmp_interfaces)

def _get_correlation_rules_cached() -> list[dict]:
    now = time.time()
    cache = _CORR_RULES_CACHE
    if cache['rules'] is not None and now - cache['ts'] < _CORR_RULES_TTL:
        return cache['rules']
    rules_list: list[dict] = []
    try:
        conn_rules = get_db_connection()
        try:
            rule_rows = conn_rules.execute('SELECT id, name, name_zh, description, severity, suggestion, conditions_json, enabled, created_at, updated_at FROM inspection_correlation_rules WHERE enabled = 1').fetchall()
            rules_list = [dict(r) for r in rule_rows]
        finally:
            conn_rules.close()
    except Exception:
        rules_list = []
    cache['rules'] = rules_list
    cache['ts'] = now
    return rules_list

def _inspect_device(device: dict, alert_stats: dict, inspection_items: list[dict], use_admin_creds: bool=False, check_items: list[str] | None=None) -> dict[str, Any]:
    device_id = str(device.get('id') or '')
    ip = device.get('ip_address') or ''
    hostname = device.get('hostname') or ip
    platform_name = device.get('platform') or 'cisco_ios'
    now = _beijing_now_iso()
    result = {'id': str(uuid.uuid4()), 'device_id': device_id, 'hostname': hostname, 'ip_address': ip, 'platform': platform_name, 'role': device.get('role') or '', 'site': device.get('site') or '', 'ping_ok': 0, 'ssh_ok': None, 'ssh_error': '', 'ping_latency_ms': None, 'health_score': 100, 'health_status': 'healthy', 'metrics_json': '{}', 'findings_json': '[]', 'checked_at': now, 'cpu_usage': None, 'memory_usage': None, 'temperature': None, 'fan_status': '', 'psu_status': '', 'interface_total': 0, 'interface_up': 0, 'interface_down': 0, 'interface_flapping': 0, 'interface_high_util': 0, 'interface_errors': 0, 'open_alerts': alert_stats.get('open_alert_count', 0), 'critical_alerts': alert_stats.get('critical_open_alerts', 0), 'compliance_status': 'unknown', 'compliance_findings': 0}
    findings: list[dict] = []
    metrics: dict[str, Any] = {}
    icmp_items = [it for it in inspection_items if (it.get('method') or '').upper() == 'ICMP']
    tcp_items = [it for it in inspection_items if (it.get('method') or '').upper() == 'TCP']
    cli_items = [it for it in inspection_items if (it.get('method') or '').upper() == 'CLI']
    snmp_items = [it for it in inspection_items if (it.get('method') or '').upper() == 'SNMP']
    shell_items = [it for it in inspection_items if (it.get('method') or '').upper() == 'SHELL']
    ssh_check: dict[str, Any] | None = None
    direct_probe_health_deduct = 0
    def _record_connection_probe_item(item: dict, value: Any, unavailable_reason: str) -> None:
        nonlocal direct_probe_health_deduct
        key = str(item.get('check_key') or '')
        if value is None:
            metrics[key] = {'value': None, 'error': unavailable_reason}
            metrics[f'{key}_status'] = 'NOT_COLLECTED'
            return
        metrics[key] = value
        direction = item.get('threshold_direction') or 'above'
        relation = _inspection_threshold_relation(direction)
        critical = item.get('critical_threshold')
        warning = item.get('warning_threshold')
        if _inspection_threshold_is_crossed(value, critical, direction):
            findings.append(make_finding('data_error', f"{item.get('name_zh') or key} 严重超标: {value} {relation}阈值 {critical}", severity='critical'))
            result['health_status'] = 'critical'
            direct_probe_health_deduct += 25
            metrics[f'{key}_status'] = 'ERROR'
        elif _inspection_threshold_is_crossed(value, warning, direction):
            findings.append(make_finding('data_error', f"{item.get('name_zh') or key} 达到告警线: {value} {relation}阈值 {warning}", severity='warning'))
            if result['health_status'] == 'healthy':
                result['health_status'] = 'warning'
            direct_probe_health_deduct += 14
            metrics[f'{key}_status'] = 'WARNING'
        else:
            metrics[f'{key}_status'] = 'SUCCESS'
    ping_result = _ping_device(ip, count=2, timeout=2)
    result['ping_ok'] = 1 if ping_result.get('success') else 0
    result['ping_latency_ms'] = ping_result.get('latency_ms')
    if not result['ping_ok']:
        findings.append(make_finding('connectivity_error', '设备 ICMP 不可达，请检查设备电源及网络路径'))
        for item in icmp_items:
            _record_connection_probe_item(item, None, '设备 ICMP 探测失败，本轮未采集时延指标')
        for item in tcp_items:
            _record_connection_probe_item(item, None, '设备 ICMP 探测失败，本轮未执行 TCP 端口探测')
        result['health_status'] = 'critical'
        result['health_score'] = 0
        result['metrics_json'] = json.dumps(metrics, ensure_ascii=False)
        result['findings_json'] = json.dumps(findings, ensure_ascii=False)
        return result
    for item in icmp_items:
        _record_connection_probe_item(item, ping_result.get('latency_ms'), 'ICMP 探测未提供可解析的 RTT 样本')
    routing_protocol_items = {protocol: [it for it in snmp_items if _inspection_routing_protocol(it) == protocol] for protocol in ('bgp', 'ospf')}
    routing_protocol_items = {protocol: items for protocol, items in routing_protocol_items.items() if items}
    routing_protocol_snapshots: dict[str, dict[str, Any]] = {}
    routing_protocol_errors: dict[str, str] = {}
    routing_cli_fallback_failed = False
    for protocol in routing_protocol_items:
        try:
            from services.routing_neighbor_service import collect_device_routing_neighbors_snmp
            snapshot = collect_device_routing_neighbors_snmp(device, protocol)
            if snapshot.get('status') == 'no_neighbors':
                raise RuntimeError(f'{protocol.upper()} SNMP neighbor table returned no rows')
            down_count, peer_states, state_error = _routing_neighbor_state_snapshot(snapshot['records'], protocol)
            if state_error:
                raise RuntimeError(state_error)
            routing_protocol_snapshots[protocol] = {'records': snapshot['records'], 'down_count': down_count, 'peer_states': peer_states, 'source': 'snmp'}
        except Exception as exc:
            routing_protocol_errors[protocol] = f'SNMP {protocol.upper()} 邻居采集失败（{type(exc).__name__}）'
    if routing_protocol_errors:
        try:
            from services.operational_data_service import collect_operational_data
            fallback_protocols = list(routing_protocol_errors)
            fallback_payload = collect_operational_data(device, categories=fallback_protocols)
            fallback_categories = {str(category.get('key') or ''): category for category in fallback_payload.get('categories') or [] if isinstance(category, dict)}
            for protocol in fallback_protocols:
                category = fallback_categories.get(protocol) or {}
                if not category.get('success'):
                    error_code = str(category.get('error_code') or 'CLI fallback unavailable')
                    routing_protocol_errors[protocol] = f'{protocol.upper()} SNMP 失败且 CLI 回退失败（{error_code}）'
                    routing_cli_fallback_failed = True
                    continue
                records = category.get('records') or []
                if not records:
                    routing_protocol_errors[protocol] = f'{protocol.upper()} CLI 回退未返回邻居记录'
                    routing_cli_fallback_failed = True
                    continue
                down_count, peer_states, state_error = _routing_neighbor_state_snapshot(records, protocol)
                if state_error:
                    routing_protocol_errors[protocol] = f'{protocol.upper()} CLI 回退解析失败'
                    routing_cli_fallback_failed = True
                    continue
                routing_protocol_snapshots[protocol] = {'records': records, 'down_count': down_count, 'peer_states': peer_states, 'source': 'cli_fallback'}
                routing_protocol_errors.pop(protocol, None)
        except Exception as exc:
            for protocol in list(routing_protocol_errors):
                routing_protocol_errors[protocol] = f'{protocol.upper()} SNMP 失败且 CLI 回退失败（{type(exc).__name__}）'
            routing_cli_fallback_failed = True
    snmp_metrics: dict = {}
    snmp_interfaces: list[dict] = []
    non_protocol_snmp_items = [item for item in snmp_items if _inspection_routing_protocol(item) is None]
    if non_protocol_snmp_items:
        needs_interface_snapshot = any(('intf_down' in str(item.get('check_key') or '').casefold() or 'interface_down' in str(item.get('check_key') or '').casefold() for item in non_protocol_snmp_items))
        snmp_metrics, snmp_interfaces = _collect_snmp_for_inspection(device, include_interface_snapshot=needs_interface_snapshot)
        if snmp_metrics.get('cpu_usage') is not None:
            result['cpu_usage'] = snmp_metrics['cpu_usage']
        if snmp_metrics.get('memory_usage') is not None:
            result['memory_usage'] = snmp_metrics['memory_usage']
        if snmp_metrics.get('temp') is not None:
            result['temperature'] = snmp_metrics['temp']
        if snmp_metrics.get('fan_status') is not None:
            result['fan_status'] = snmp_metrics['fan_status']
        if snmp_metrics.get('psu_status') is not None:
            result['psu_status'] = snmp_metrics['psu_status']
        if snmp_interfaces:
            result['interface_total'] = len(snmp_interfaces)
            result['interface_up'] = sum((1 for i in snmp_interfaces if str(i.get('status', '')).lower() in ('up', '1')))
            result['interface_down'] = sum((1 for i in snmp_interfaces if str(i.get('status', '')).lower() in ('down', '2', 'notconnect') and str(i.get('admin_status', '')).lower() not in ('down', '2')))
    raw_outputs: dict[str, str] = {}
    if cli_items or tcp_items or check_items:
        mgmt_port = int(device.get('management_port') or 22)
        ssh_check = _check_ssh(ip, port=mgmt_port, timeout=3)
        if not ssh_check.get('success'):
            result['ssh_ok'] = 0
            result['ssh_error'] = ssh_check.get('error', '')
            for item in tcp_items:
                _record_connection_probe_item(item, None, 'SSH 管理端口探测失败；连接错误已在巡检结果中记录')
            findings.append(make_finding('connectivity_error', f'SSH 端口 {mgmt_port} 不通，请检查防火墙策略或 SSH 服务状态', raw_error=ssh_check.get('error', '')))
            if not snmp_items:
                result['health_status'] = 'critical'
                result['health_score'] = 20
                result['metrics_json'] = json.dumps(metrics, ensure_ascii=False)
                result['findings_json'] = json.dumps(findings, ensure_ascii=False)
                return result
            result['health_status'] = 'warning'
            cli_items = []
        else:
            for item in tcp_items:
                _record_connection_probe_item(item, ssh_check.get('latency_ms'), 'TCP 管理端口探测未提供可解析的连接时延')
            commands_set = {item.get('command') or '' for item in cli_items if item.get('command')}
            if check_items:
                matched_cmds_and_keys = {item.get('command') for item in inspection_items} | {item.get('check_key') for item in inspection_items}
                for ci in check_items:
                    ci_clean = ci.strip()
                    if ci_clean and ci_clean not in matched_cmds_and_keys:
                        commands_set.add(ci_clean)
            commands_needed = sorted(list(commands_set))
            if commands_needed:
                if any((item.get('use_admin_creds', 0) == 1 for item in cli_items)):
                    use_admin_creds = True
                try:
                    raw_outputs = _netmiko_collect(device, commands_needed, use_admin_creds)
                    result['ssh_ok'] = 1
                except Exception as e:
                    result['ssh_ok'] = 0
                    err_str = str(e)
                    result['ssh_error'] = err_str
                    err_lower = err_str.lower()
                    if 'authentication' in err_lower or '认证失败' in err_str:
                        findings.append(make_finding('auth_error', 'SSH 认证失败，请核查账号密码或密钥配置', raw_error=err_str))
                    elif 'timeout' in err_lower or 'timed out' in err_lower or '连接超时' in err_str:
                        findings.append(make_finding('connectivity_error', 'SSH 连接超时，设备响应缓慢或网络延迟过高', raw_error=err_str))
                    elif 'reset' in err_lower or 'disconnected' in err_lower or '中断' in err_str:
                        findings.append(make_finding('connectivity_error', 'SSH 会话意外中断，设备可能已重启或连接被重置', raw_error=err_str, severity='warning'))
                    else:
                        findings.append(make_finding('connectivity_error', f'SSH 采集失败: {err_str}', raw_error=err_str))
                    if not snmp_items:
                        result['health_status'] = 'critical'
                        result['health_score'] = min(30, max(0, 100 - direct_probe_health_deduct))
                        result['metrics_json'] = json.dumps(metrics, ensure_ascii=False)
                        result['findings_json'] = json.dumps(findings, ensure_ascii=False)
                        return result
                    result['health_status'] = 'warning'
                    cli_items = []
            elif result['ssh_ok'] is None:
                result['ssh_ok'] = 1
    else:
        result['ssh_ok'] = 1 if any((snapshot.get('source') == 'cli_fallback' for snapshot in routing_protocol_snapshots.values())) else None
    if routing_cli_fallback_failed:
        result['ssh_ok'] = 0
    if shell_items:
        conn = get_db_connection()
        try:
            items_by_script: dict[str, list[dict]] = {}
            unbound_items: list[dict] = []
            for item in shell_items:
                script_id = str(item.get('script_id') or '').strip()
                if script_id:
                    items_by_script.setdefault(script_id, []).append(item)
                else:
                    unbound_items.append(item)
            if unbound_items:
                full_row = conn.execute('SELECT content FROM scripts WHERE id = ?', ('insp_linux_full',)).fetchone()
                if full_row and full_row['content']:
                    out = _execute_shell_script(ip, full_row['content'], device)
                    raw_outputs['insp_linux_full'] = out
                    for item in unbound_items:
                        if not item.get('command'):
                            item['command'] = 'insp_linux_full'
            for script_id, grouped_items in items_by_script.items():
                script_row = conn.execute('SELECT content FROM scripts WHERE id = ?', (script_id,)).fetchone()
                if script_row and script_row['content']:
                    out = _execute_shell_script(ip, script_row['content'], device)
                    raw_outputs[f'script_{script_id}'] = out
                    for item in grouped_items:
                        if not item.get('command'):
                            item['command'] = f'script_{script_id}'
        finally:
            conn.close()
    enable_err = raw_outputs.pop('__ENABLE_FAILED__', None)
    if enable_err:
        findings.append(make_finding('auth_error', 'Enable 提权失败，部分 show 命令可能被拒绝，请检查 enable secret 或 AAA 配置', raw_error=str(enable_err), severity='warning'))
        if result['health_status'] == 'healthy':
            result['health_status'] = 'warning'
    health_deduct = 0
    active_items = cli_items + snmp_items + shell_items
    last_metrics_raw = _get_last_metrics_dict(device_id) or {}
    for item in active_items:
        check_key = item.get('check_key') or ''
        name_zh = item.get('name_zh') or item.get('name') or check_key
        parse_type = (item.get('parse_type') or 'numeric').lower()
        warn_threshold = item.get('warning_threshold')
        crit_threshold = item.get('critical_threshold')
        item_method = (item.get('method') or '').upper()
        item_protocol = _inspection_routing_protocol(item) if item_method == 'SNMP' else None
        item_peer_states: dict[str, str] | None = None
        if item_method == 'SNMP':
            if item_protocol and item_protocol in routing_protocol_snapshots:
                protocol_snapshot = routing_protocol_snapshots[item_protocol]
                value = protocol_snapshot['down_count']
                item_peer_states = protocol_snapshot['peer_states']
                err = ''
            elif item_protocol:
                value, err = (None, routing_protocol_errors.get(item_protocol, f'{item_protocol.upper()} SNMP 邻居采集失败'))
            else:
                value, err = _extract_snmp_item_value(item, snmp_metrics, snmp_interfaces)
        else:
            value, err = _extract_item_value(item, raw_outputs)
        if err and value is None:
            if item_method == 'SNMP' and _is_unavailable_snmp_snapshot_error(err):
                metrics[check_key] = {'value': None, 'error': err}
                metrics[f'{check_key}_status'] = 'NOT_COLLECTED'
                continue
            if item_method == 'SHELL' and '指标未采集' in err:
                metrics[check_key] = {'value': None, 'error': err}
                metrics[f'{check_key}_status'] = 'NOT_COLLECTED'
                continue
            metrics[check_key] = {'value': None, 'error': err}
            metrics[f'{check_key}_status'] = 'ERROR'
            findings.append(make_finding('parse_error' if 'TextFSM' in err or '解析' in err or '模板' in err or ('字段' in err) else 'command_error', f'{name_zh} 数据采集/解析失败: {err}', raw_error=err))
            health_deduct += 10
            if result['health_status'] == 'healthy':
                result['health_status'] = 'warning'
            continue
        if value is None:
            metrics[check_key] = {'value': None, 'error': '指标未采集'}
            metrics[f'{check_key}_status'] = 'NOT_COLLECTED'
            continue
        metrics[check_key] = value
        if item_protocol and item_protocol in routing_protocol_snapshots:
            metrics[f'{check_key}_collector'] = routing_protocol_snapshots[item_protocol].get('source', 'snmp')
        if item_peer_states is not None:
            _record_routing_neighbor_state_changes(item, item_peer_states, last_metrics_raw, metrics, findings)
            value = metrics.get(check_key, value)
        is_abnormal = False
        metric_status = 'SUCCESS'
        threshold_direction = item.get('threshold_direction') or 'above'
        threshold_relation = _inspection_threshold_relation(threshold_direction)
        if parse_type in ('numeric', 'count') and isinstance(value, (int, float)):
            if _inspection_threshold_is_crossed(value, crit_threshold, threshold_direction):
                findings.append(make_finding('data_error', f'{name_zh} 严重超标: {value} {threshold_relation}阈值 {crit_threshold}', severity='critical'))
                health_deduct += 25
                if result['health_status'] != 'critical':
                    result['health_status'] = 'critical'
                is_abnormal = True
            elif _inspection_threshold_is_crossed(value, warn_threshold, threshold_direction):
                findings.append(make_finding('data_error', f'{name_zh} 达到告警线: {value} {threshold_relation}阈值 {warn_threshold}', severity='warning'))
                health_deduct += 14
                if result['health_status'] == 'healthy':
                    result['health_status'] = 'warning'
                is_abnormal = True
        elif parse_type == 'diff' and isinstance(value, (int, float)):
            last_val = None
            _lv = last_metrics_raw.get(check_key)
            if _lv is not None:
                try:
                    last_val = float(_lv)
                except (TypeError, ValueError):
                    last_val = None
            if last_val is not None and last_val > 0:
                change_pct = abs(value - last_val) / last_val * 100.0
                metrics[f'{check_key}_last'] = last_val
                metrics[f'{check_key}_change_pct'] = round(change_pct, 2)
                if _inspection_threshold_is_crossed(change_pct, crit_threshold, threshold_direction):
                    findings.append(make_finding('data_error', f'{name_zh} 变化异常: 上次 {last_val} → 本次 {value}（变化 {change_pct:.1f}%，{threshold_relation}阈值 {crit_threshold}%）', severity='critical'))
                    health_deduct += 20
                    if result['health_status'] != 'critical':
                        result['health_status'] = 'critical'
                    is_abnormal = True
                elif _inspection_threshold_is_crossed(change_pct, warn_threshold, threshold_direction):
                    findings.append(make_finding('data_error', f'{name_zh} 变化提醒: 上次 {last_val} → 本次 {value}（变化 {change_pct:.1f}%，{threshold_relation}阈值 {warn_threshold}%）', severity='warning'))
                    health_deduct += 10
                    if result['health_status'] == 'healthy':
                        result['health_status'] = 'warning'
                    is_abnormal = True
        elif parse_type == 'status' and value is not None:
            component_state = item_method == 'SNMP' and (check_key.casefold().endswith('_fan') or check_key.casefold().endswith('_psu'))
            metric_status, finding_severity = _classify_inspection_status(value, item.get('expected_value'), component_state=component_state, allow_expected_substring=(item.get('category') or '').casefold() == 'compliance')
            if metric_status == 'NOT_COLLECTED':
                metrics[f'{check_key}_status'] = metric_status
                continue
            if finding_severity:
                expected = str(item.get('expected_value') or '').strip()
                title = f'{name_zh} 状态异常: {value}' if not expected else f"{name_zh} 状态不符合期望值: 期望 '{expected}'，实际 '{value}'"
                findings.append(make_finding('data_error', title, severity=finding_severity))
                health_deduct += 20 if finding_severity == 'critical' else 5 if (item.get('category') or '').casefold() == 'compliance' else 10
                if finding_severity == 'critical':
                    result['health_status'] = 'critical'
                elif result['health_status'] == 'healthy':
                    result['health_status'] = 'warning'
                is_abnormal = True
        metrics[f'{check_key}_status'] = metric_status if parse_type == 'status' else 'ERROR' if is_abnormal else 'SUCCESS'
    compliance_items = [it for it in inspection_items if (it.get('category') or '').lower() == 'compliance']
    if compliance_items:
        compliance_pass = 0
        compliance_total = len(compliance_items)
        for ci in compliance_items:
            ck = ci.get('check_key', '')
            val = metrics.get(ck)
            if val is None or isinstance(val, dict):
                continue
            if metrics.get(f'{ck}_status') != 'SUCCESS':
                continue
            expected = ci.get('expected_value', '')
            if not expected:
                compliance_pass += 1
            elif _inspection_status_matches_expected(val, expected, allow_substring=True):
                compliance_pass += 1
        if compliance_total > 0:
            if compliance_pass == compliance_total:
                result['compliance_status'] = 'compliant'
            elif compliance_pass == 0:
                result['compliance_status'] = 'non_compliant'
            else:
                result['compliance_status'] = 'partial'
    result['health_score'] = max(0, 100 - health_deduct - direct_probe_health_deduct)
    result['metrics_json'] = json.dumps(metrics, ensure_ascii=False)
    from services.platform_registry_service import redact_raw_output
    safe_raw_outputs = {command: redact_raw_output(str(output or '')) for command, output in raw_outputs.items()}
    raw_outputs_json, was_truncated = _truncate_raw_outputs_json(safe_raw_outputs, _RAW_OUTPUTS_MAX_BYTES)
    if was_truncated:
        findings.append(make_finding('data_error', '原始输出超过限制，已截断', severity='info'))
    result['findings_json'] = json.dumps(findings, ensure_ascii=False)
    result['raw_outputs_json'] = raw_outputs_json
    try:
        analysis = analyze_device_inspection(device, metrics, inspection_items, last_metrics_raw)
        result['analysis_json'] = json.dumps(analysis, ensure_ascii=False)
    except Exception as ae:
        logger.warning(f'Analysis failed for {hostname}: {ae}')
        result['analysis_json'] = '[]'
    correlated_risks = []
    try:
        rules_list = _get_correlation_rules_cached()
        if rules_list:
            correlated_risks = correlate_risk_patterns(metrics, rules_list, last_metrics_raw)
    except Exception as ce:
        logger.warning(f'Correlation analysis failed for {hostname}: {ce}')
        correlated_risks = []
    result['correlated_risks_json'] = json.dumps(correlated_risks, ensure_ascii=False)
    for key_pair in (('cpu_util', 'cpu_usage'), ('mem_util', 'memory_usage'), ('memory', 'memory_usage')):
        mkey, rkey = key_pair
        for k, v in metrics.items():
            if k.endswith(mkey) and isinstance(v, (int, float)):
                result[rkey] = v
                break
    return result

def _inspect_network_device(device: dict, alert_stats: dict, inspection_items: list, use_admin_creds: bool=False, check_items: list | None=None) -> dict:
    return _inspect_device(device, alert_stats, inspection_items, use_admin_creds, check_items)

def _inspect_server_device(device: dict, alert_stats: dict, shell_items: list) -> dict:
    return _inspect_device(device, alert_stats, shell_items, False, None)

def _inspect_single_device(device: dict[str, Any], alert_stats: dict[str, int], check_items: list[str] | None=None, use_admin_creds: bool=False) -> dict[str, Any]:
    device_id = str(device.get('id') or '')
    ip = device.get('ip_address') or ''
    hostname = device.get('hostname') or ip
    platform_name = (device.get('platform') or 'Linux').lower()
    category = str(device.get('device_category') or '').lower()
    is_server = platform_name in {p.lower() for p in _SERVER_PLATFORMS} or 'server' in category
    is_network_device = platform_name in _NETWORK_PLATFORMS and (not is_server)
    item_vendor = 'linux' if is_server else platform_name
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT id, name, name_zh, category, check_key, description, method, command, script_id, warning_threshold, critical_threshold, parse_type, expected_value, unit, threshold_direction, vendor, oid, use_admin_creds, created_at, updated_at FROM inspection_items WHERE (LOWER(vendor) = LOWER(?) OR LOWER(vendor) = 'generic' OR vendor = '') AND COALESCE(enabled, 1) = 1", (item_vendor,)).fetchall()
        matched_items = [dict(r) for r in rows]
    except Exception as e:
        logger.warning(f'Failed to load inspection items for {item_vendor}: {e}')
        matched_items = []
    finally:
        conn.close()
    if check_items:
        norm_checks = {c.strip().lower() for c in check_items if c.strip()}
        matched_items = [it for it in matched_items if (it.get('check_key') or '').strip().lower() in norm_checks or (it.get('command') or '').strip().lower() in norm_checks]
    if any((it.get('use_admin_creds', 0) == 1 for it in matched_items)):
        use_admin_creds = True
    all_items = matched_items
    return _inspect_device(device, alert_stats, all_items, use_admin_creds, check_items)

def _inspect_single_device_legacy(device: dict[str, Any], alert_stats: dict[str, int], check_items: list[str] | None=None) -> dict[str, Any]:
    return _inspect_single_device(device, alert_stats, check_items)

def run_inspection(scope_type: str='all', scope_filter: str='', trigger_type: str='manual', schedule_id: str | None=None, created_by: str='system', check_items: list[str] | None=None, use_admin_creds: bool=False) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        run_id = str(uuid.uuid4())
        started_at = _beijing_now_iso()
        devices = _load_devices(conn, scope_type, scope_filter)
        if not devices:
            return {'success': False, 'message': '未找到匹配的设备', 'run_id': run_id}
        conn.execute("INSERT INTO inspection_runs\n                (id, schedule_id, trigger_type, scope_type, scope_filter, status,\n                 started_at, total_devices, created_by)\n               VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?)", (run_id, schedule_id, trigger_type, scope_type, scope_filter, started_at, len(devices), created_by))
        conn.commit()
        device_ids = [str(d.get('id') or '') for d in devices if d.get('id')]
        alert_stats_map = _build_open_alert_stats(conn, device_ids)
        results: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(_MAX_CONCURRENT, len(devices))) as executor:
            futures = {executor.submit(_inspect_single_device, dict(d), alert_stats_map.get(str(d.get('id') or ''), {}), check_items, use_admin_creds): d for d in devices}
            device_timeout = _SSH_COMMAND_TIMEOUT + 10
            for future in as_completed(futures):
                device = futures[future]
                try:
                    result = future.result(timeout=device_timeout)
                    result['run_id'] = run_id
                    results.append(result)
                except TimeoutError as te:
                    logger.error(f"Inspection timeout for {device.get('hostname')}: {te}")
                    future.cancel()
                    results.append({'id': str(uuid.uuid4()), 'run_id': run_id, 'device_id': str(device.get('id') or ''), 'hostname': device.get('hostname') or '', 'ip_address': device.get('ip_address') or '', 'platform': device.get('platform') or '', 'health_status': 'critical', 'health_score': 0, 'findings_json': json.dumps([make_finding('system_error', '设备采集超时，已跳过', raw_error=str(te), severity='warning')], ensure_ascii=False), 'checked_at': _beijing_now_iso(), 'ping_ok': 0, 'ssh_ok': 0, 'metrics_json': '{}', 'analysis_json': '[]', 'raw_outputs_json': '{}'})
                except Exception as exc:
                    logger.error(f"Inspection failed for {device.get('hostname')}: {exc}")
                    results.append({'id': str(uuid.uuid4()), 'run_id': run_id, 'device_id': str(device.get('id') or ''), 'hostname': device.get('hostname') or '', 'ip_address': device.get('ip_address') or '', 'platform': device.get('platform') or '', 'health_status': 'critical', 'health_score': 0, 'findings_json': json.dumps([make_finding('system_error', f'巡检异常: {exc}', raw_error=str(exc), severity='critical')], ensure_ascii=False), 'checked_at': _beijing_now_iso(), 'ping_ok': 0, 'ssh_ok': 0, 'metrics_json': '{}'})
        insert_sql = 'INSERT INTO inspection_results\n                (id, run_id, device_id, hostname, ip_address, platform, role, site,\n                 ping_ok, ping_latency_ms, ssh_ok, ssh_error,\n                 health_score, health_status,\n                 cpu_usage, memory_usage, temperature, fan_status, psu_status,\n                 interface_total, interface_up, interface_down, interface_flapping,\n                 interface_high_util, interface_errors,\n                 open_alerts, critical_alerts,\n                 compliance_status, compliance_findings, findings_json, metrics_json,\n                 raw_outputs_json, analysis_json, checked_at)\n               VALUES %s'
        def _scalar_metric(value: Any) -> int | float | None:
            if value is None:
                return None
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, dict):
                inner = value.get('value')
                return inner if isinstance(inner, (int, float)) and (not isinstance(inner, bool)) else None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
        def _status_metric_storage(value: Any) -> Any:
            return 'true' if isinstance(value, bool) and value else 'false' if isinstance(value, bool) else value
        db_rows = []
        for r in results:
            db_rows.append((r.get('id'), r.get('run_id'), r.get('device_id'), r.get('hostname'), r.get('ip_address'), r.get('platform'), r.get('role', ''), r.get('site', ''), r.get('ping_ok', 0), r.get('ping_latency_ms'), r.get('ssh_ok', 0), r.get('ssh_error', ''), r.get('health_score', 100), r.get('health_status', 'unknown'), _scalar_metric(r.get('cpu_usage')), _scalar_metric(r.get('memory_usage')), _scalar_metric(r.get('temperature')), _status_metric_storage(r.get('fan_status', '')), _status_metric_storage(r.get('psu_status', '')), r.get('interface_total', 0), r.get('interface_up', 0), r.get('interface_down', 0), r.get('interface_flapping', 0), r.get('interface_high_util', 0), r.get('interface_errors', 0), r.get('open_alerts', 0), r.get('critical_alerts', 0), r.get('compliance_status', 'unknown'), r.get('compliance_findings', 0), r.get('findings_json', '[]'), r.get('metrics_json', '{}'), r.get('raw_outputs_json', '{}'), r.get('analysis_json', '[]'), r.get('checked_at')))
        try:
            if type(conn).__name__ == '_PgConnection':
                execute_values_batch(conn, insert_sql, db_rows, page_size=100)
            else:
                row_sql = insert_sql.replace('VALUES %s', 'VALUES (' + ', '.join(['?'] * 34) + ')')
                for row_params in db_rows:
                    conn.execute(row_sql, row_params)
            write_failed_count = 0
        except Exception as write_err:
            logger.error(f'[Inspection] Batch DB write failed: {write_err}')
            write_failed_count = len(db_rows)
        success_count = sum((1 for r in results if r['ping_ok'] or r['ssh_ok']))
        failed_count = sum((1 for r in results if not r['ping_ok'] and (not r['ssh_ok']) and (r['health_status'] == 'critical')))
        unreachable_count = sum((1 for r in results if not r['ping_ok'] and (not r['ssh_ok'])))
        healthy_count = sum((1 for r in results if r['health_status'] == 'healthy'))
        warning_count = sum((1 for r in results if r['health_status'] == 'warning'))
        critical_count = sum((1 for r in results if r['health_status'] == 'critical'))
        scores = [r['health_score'] for r in results if r['health_score'] is not None]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0
        try:
            run_analysis_sum = summarize_run_analysis(results)
            analysis_sum_json = json.dumps(run_analysis_sum, ensure_ascii=False)
        except Exception as sum_err:
            logger.error(f'[Inspection] Failed to summarize analysis for run {run_id}: {sum_err}')
            analysis_sum_json = '{}'
        completed_at = _beijing_now_iso()
        conn.execute("UPDATE inspection_runs SET\n                status='completed', completed_at=?, success_count=?, failed_count=?,\n                unreachable_count=?, healthy_count=?, warning_count=?, critical_count=?,\n                avg_health_score=?, analysis_summary_json=?\n               WHERE id=?", (completed_at, success_count, failed_count, unreachable_count, healthy_count, warning_count, critical_count, avg_score, analysis_sum_json, run_id))
        if schedule_id:
            conn.execute('UPDATE inspection_schedules SET last_run_at=? WHERE id=?', (completed_at, schedule_id))
        conn.commit()
        logger.info(f'[Inspection] Run {run_id} completed: {len(results)} devices, healthy={healthy_count}, warning={warning_count}, critical={critical_count}')
        return {'success': True, 'run_id': run_id, 'total_devices': len(results), 'success_count': success_count, 'unreachable_count': unreachable_count, 'healthy_count': healthy_count, 'warning_count': warning_count, 'critical_count': critical_count, 'avg_health_score': avg_score}
    except Exception as exc:
        logger.error(f'[Inspection] Run failed: {exc}')
        try:
            conn.execute("UPDATE inspection_runs SET status='failed', completed_at=? WHERE id=?", (_beijing_now_iso(), run_id))
            conn.commit()
        except Exception:
            pass
        return {'success': False, 'message': str(exc), 'run_id': run_id}
    finally:
        conn.close()

def _load_devices(conn, scope_type: str, scope_filter: str) -> list[dict[str, Any]]:
    select = 'id, hostname, ip_address, platform, vendor, model, status, compliance, role, site, cpu_usage, memory_usage, temp, fan_status, psu_status, username, password, normal_username, normal_password, admin_username, admin_password, management_port, enable_password, credential_source, vault_path, snmp_community, snmp_port, collection_policy_json'
    if scope_type == 'all':
        rows = conn.execute(f'SELECT {select} FROM devices ORDER BY hostname').fetchall()
    elif scope_type == 'site':
        rows = conn.execute(f'SELECT {select} FROM devices WHERE site=? ORDER BY hostname', (scope_filter,)).fetchall()
    elif scope_type == 'device':
        rows = conn.execute(f'SELECT {select} FROM devices WHERE id=? ORDER BY hostname', (scope_filter,)).fetchall()
    elif scope_type == 'devices':
        ids = [x.strip() for x in scope_filter.split(',') if x.strip()]
        if not ids:
            return []
        placeholders = ','.join(('?' for _ in ids))
        rows = conn.execute(f'SELECT {select} FROM devices WHERE id IN ({placeholders}) ORDER BY hostname', tuple(ids)).fetchall()
    elif scope_type == 'role':
        rows = conn.execute(f'SELECT {select} FROM devices WHERE role=? ORDER BY hostname', (scope_filter,)).fetchall()
    elif scope_type == 'ip':
        ips = [x.strip() for x in scope_filter.split(',') if x.strip()]
        if not ips:
            return []
        placeholders = ','.join(('?' for _ in ips))
        rows = conn.execute(f'SELECT {select} FROM devices WHERE ip_address IN ({placeholders}) ORDER BY hostname', tuple(ips)).fetchall()
    elif scope_type == 'tags':
        tags = [x.strip() for x in scope_filter.split(',') if x.strip()]
        if not tags:
            return []
        from services.tag_service import find_devices_by_tags
        placeholders = ','.join(('?' for _ in tags))
        device_ids = conn.execute(f"\n            SELECT DISTINCT dt.resource_id AS device_id\n            FROM tag_assignments dt\n            JOIN tag_definitions td ON td.id = dt.tag_id\n            WHERE dt.resource_type='device' AND (td.code IN ({placeholders}) OR td.id IN ({placeholders}))\n        ", tuple(tags) * 2).fetchall()
        ids = [str(r['device_id']) for r in device_ids]
        if not ids:
            return []
        id_placeholders = ','.join(('?' for _ in ids))
        rows = conn.execute(f'SELECT {select} FROM devices WHERE id IN ({id_placeholders}) ORDER BY hostname', tuple(ids)).fetchall()
    else:
        rows = conn.execute(f'SELECT {select} FROM devices ORDER BY hostname').fetchall()
    res = []
    for r in rows:
        item = dict(r)
        item['interface_data'] = fetch_interface_data(conn, item['id'])
        res.append(item)
    return res

def _enrich_run_names(conn, runs: list[dict]) -> list[dict]:
    sched_ids = {r.get('schedule_id') for r in runs if r.get('schedule_id')}
    job_ids = {r.get('created_by').split(':', 1)[1] for r in runs if str(r.get('created_by')).startswith('scheduler:')}
    sched_map = {}
    if sched_ids:
        rows = conn.execute(f"SELECT id, name FROM inspection_schedules WHERE id IN ({','.join('?' * len(sched_ids))})", tuple(sched_ids)).fetchall()
        sched_map.update({r['id']: r['name'] for r in rows})
    if job_ids:
        rows = conn.execute(f"SELECT id, name FROM scheduled_jobs WHERE id IN ({','.join('?' * len(job_ids))})", tuple(job_ids)).fetchall()
        sched_map.update({f"job:{r['id']}": r['name'] for r in rows})
    for r in runs:
        name = sched_map.get(r.get('schedule_id'))
        if not name and str(r.get('created_by')).startswith('scheduler:'):
            name = sched_map.get(f"job:{r.get('created_by').split(':', 1)[1]}")
        if name:
            r['schedule_name'] = name
            r['name'] = name
    return runs

def get_inspection_runs(limit: int=20, offset: int=0) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        total = conn.execute('SELECT COUNT(*) FROM inspection_runs').fetchone()[0]
        rows = conn.execute('SELECT id, schedule_id, trigger_type, scope_type, scope_filter, status, started_at, completed_at, total_devices, success_count, failed_count, unreachable_count, healthy_count, warning_count, critical_count, avg_health_score, created_by, error_message, analysis_summary_json FROM inspection_runs ORDER BY started_at DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
        items = _enrich_run_names(conn, [dict(r) for r in rows])
        return {'total': total, 'items': items}
    finally:
        conn.close()

def get_inspection_run_detail(run_id: str) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        run = conn.execute('SELECT id, schedule_id, trigger_type, scope_type, scope_filter, status, started_at, completed_at, total_devices, success_count, failed_count, unreachable_count, healthy_count, warning_count, critical_count, avg_health_score, created_by, error_message, analysis_summary_json FROM inspection_runs WHERE id=?', (run_id,)).fetchone()
        if not run:
            return None
        results = conn.execute('SELECT id, run_id, device_id, hostname, ip_address, platform, role, site, ping_ok, ping_latency_ms, ssh_ok, ssh_error, health_score, health_status, cpu_usage, memory_usage, temperature, fan_status, psu_status, interface_total, interface_up, interface_down, interface_flapping, interface_high_util, interface_errors, open_alerts, critical_alerts, compliance_status, compliance_findings, findings_json, metrics_json, raw_outputs_json, analysis_json, checked_at FROM inspection_results WHERE run_id=? ORDER BY health_score ASC, hostname ASC', (run_id,)).fetchall()
        run_dict = _enrich_run_names(conn, [dict(run)])[0]
        run_dict['results'] = [dict(r) for r in results]
        return run_dict
    finally:
        conn.close()

def get_device_inspection_history(device_id: str, limit: int=10) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        rows = conn.execute('SELECT id, run_id, device_id, hostname, ip_address, platform, role, site, ping_ok, ping_latency_ms, ssh_ok, ssh_error, health_score, health_status, cpu_usage, memory_usage, temperature, fan_status, psu_status, interface_total, interface_up, interface_down, interface_flapping, interface_high_util, interface_errors, open_alerts, critical_alerts, compliance_status, compliance_findings, findings_json, metrics_json, raw_outputs_json, analysis_json, checked_at FROM inspection_results WHERE device_id=? ORDER BY checked_at DESC LIMIT ?', (device_id, limit)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def list_schedules(limit: int=100, offset: int=0) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        total = conn.execute('SELECT COUNT(*) FROM inspection_schedules').fetchone()[0]
        rows = conn.execute('SELECT id, name, cron_expr, scope_type, scope_filter, enabled, last_run_at, created_by, created_at, updated_at, scheduled_at, expires_at, description, check_items FROM inspection_schedules ORDER BY created_at DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
        return {'total': total, 'items': [dict(r) for r in rows]}
    finally:
        conn.close()

def create_schedule(name: str, cron_expr: str='', scope_type: str='all', scope_filter: str='', created_by: str='system', scheduled_at: str='', expires_at: str='', description: str='', check_items: list[str]=[]) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        schedule_id = str(uuid.uuid4())
        now = _beijing_now_iso()
        conn.execute('INSERT INTO inspection_schedules\n                (id, name, cron_expr, scope_type, scope_filter, enabled, created_by, created_at, updated_at, scheduled_at, expires_at, description, check_items)\n               VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)', (schedule_id, name, cron_expr, scope_type, scope_filter, created_by, now, now, scheduled_at, expires_at, description, json.dumps(check_items)))
        conn.commit()
        return {'id': schedule_id, 'name': name, 'cron_expr': cron_expr, 'scheduled_at': scheduled_at, 'expires_at': expires_at, 'scope_type': scope_type, 'scope_filter': scope_filter, 'enabled': True, 'description': description, 'check_items': check_items}
    finally:
        conn.close()

def update_schedule(schedule_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, name, cron_expr, scope_type, scope_filter, enabled, last_run_at, created_by, created_at, updated_at, scheduled_at, expires_at, description, check_items FROM inspection_schedules WHERE id=?', (schedule_id,)).fetchone()
        if not row:
            return None
        allowed = {'name', 'cron_expr', 'scope_type', 'scope_filter', 'enabled', 'scheduled_at', 'expires_at', 'description', 'check_items'}
        sets = []
        params = []
        for k, v in updates.items():
            if k in allowed:
                sets.append(f'{k}=?')
                params.append(json.dumps(v) if k == 'check_items' else v)
        if not sets:
            return dict(row)
        sets.append('updated_at=?')
        params.append(_beijing_now_iso())
        params.append(schedule_id)
        conn.execute(f"UPDATE inspection_schedules SET {', '.join(sets)} WHERE id=?", tuple(params))
        conn.commit()
        updated = conn.execute('SELECT id, name, cron_expr, scope_type, scope_filter, enabled, last_run_at, created_by, created_at, updated_at, scheduled_at, expires_at, description, check_items FROM inspection_schedules WHERE id=?', (schedule_id,)).fetchone()
        return dict(updated) if updated else None
    finally:
        conn.close()

def delete_schedule(schedule_id: str) -> bool:
    conn = get_db_connection()
    try:
        cursor = conn.execute('DELETE FROM inspection_schedules WHERE id=?', (schedule_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()

def run_scheduled_inspections():
    conn = get_db_connection()
    try:
        schedules = conn.execute('SELECT id, name, cron_expr, scope_type, scope_filter, enabled, last_run_at, created_by, created_at, updated_at, scheduled_at, expires_at, description, check_items FROM inspection_schedules WHERE enabled=1').fetchall()
    finally:
        conn.close()
    for schedule in schedules:
        schedule = dict(schedule)
        schedule_id = schedule['id']
        logger.info(f"[Inspection] Running scheduled inspection: {schedule.get('name')} ({schedule_id})")
        try:
            check_items_raw = schedule.get('check_items')
            check_items = None
            try:
                if check_items_raw:
                    check_items = json.loads(check_items_raw)
            except Exception:
                pass
            run_inspection(scope_type=schedule.get('scope_type') or 'all', scope_filter=schedule.get('scope_filter') or '', trigger_type='scheduled', schedule_id=schedule_id, created_by='scheduler', check_items=check_items)
        except Exception as exc:
            logger.error(f'[Inspection] Scheduled inspection {schedule_id} failed: {exc}')

def compare_runs(run_id_a: str, run_id_b: str) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        results_a = conn.execute('SELECT id, run_id, device_id, hostname, ip_address, platform, role, site, ping_ok, ping_latency_ms, ssh_ok, ssh_error, health_score, health_status, cpu_usage, memory_usage, temperature, fan_status, psu_status, interface_total, interface_up, interface_down, interface_flapping, interface_high_util, interface_errors, open_alerts, critical_alerts, compliance_status, compliance_findings, findings_json, metrics_json, raw_outputs_json, analysis_json, checked_at FROM inspection_results WHERE run_id=?', (run_id_a,)).fetchall()
        results_b = conn.execute('SELECT id, run_id, device_id, hostname, ip_address, platform, role, site, ping_ok, ping_latency_ms, ssh_ok, ssh_error, health_score, health_status, cpu_usage, memory_usage, temperature, fan_status, psu_status, interface_total, interface_up, interface_down, interface_flapping, interface_high_util, interface_errors, open_alerts, critical_alerts, compliance_status, compliance_findings, findings_json, metrics_json, raw_outputs_json, analysis_json, checked_at FROM inspection_results WHERE run_id=?', (run_id_b,)).fetchall()
        map_a = {r['device_id']: dict(r) for r in results_a}
        map_b = {r['device_id']: dict(r) for r in results_b}
        all_ids = set(map_a.keys()) | set(map_b.keys())
        changes: list[dict[str, Any]] = []
        for device_id in all_ids:
            a = map_a.get(device_id)
            b = map_b.get(device_id)
            if a and (not b):
                changes.append({'device_id': device_id, 'hostname': a.get('hostname'), 'change': 'removed'})
            elif b and (not a):
                changes.append({'device_id': device_id, 'hostname': b.get('hostname'), 'change': 'added'})
            elif a and b:
                diffs = []
                if a.get('health_status') != b.get('health_status'):
                    diffs.append(f"健康状态: {a.get('health_status')} → {b.get('health_status')}")
                score_a = a.get('health_score') or 0
                score_b = b.get('health_score') or 0
                if abs(score_a - score_b) >= 10:
                    diffs.append(f'健康评分: {score_a} → {score_b}')
                if a.get('ping_ok') != b.get('ping_ok'):
                    diffs.append(f"Ping: {('通' if a.get('ping_ok') else '不通')} → {('通' if b.get('ping_ok') else '不通')}")
                if diffs:
                    changes.append({'device_id': device_id, 'hostname': b.get('hostname'), 'change': 'changed', 'details': diffs})
        return {'run_a': run_id_a, 'run_b': run_id_b, 'total_devices_a': len(map_a), 'total_devices_b': len(map_b), 'changes': changes}
    finally:
        conn.close()

def list_inspection_items(*, q: str='', category: str='', method: str='', vendor: str='', page: int | None=None, page_size: int=20) -> list[dict[str, Any]] | dict[str, Any]:
    conn = get_db_connection()
    try:
        def _filter_parts(*, include_category: bool, include_method: bool, include_vendor: bool=True) -> tuple[list[str], list[str]]:
            clauses: list[str] = []
            params: list[str] = []
            if q.strip():
                clauses.append("(LOWER(name) LIKE ? OR LOWER(COALESCE(name_zh, '')) LIKE ? OR LOWER(COALESCE(check_key, '')) LIKE ? OR LOWER(COALESCE(command, '')) LIKE ? OR LOWER(COALESCE(description, '')) LIKE ? OR LOWER(COALESCE(vendor, '')) LIKE ?)")
                fuzzy = f'%{q.strip().lower()}%'
                params.extend([fuzzy] * 6)
            if include_category and category and (category.lower() != 'all'):
                clauses.append("LOWER(COALESCE(category, '')) = ?")
                params.append(category.lower())
            if include_method and method and (method.lower() != 'all'):
                clauses.append("LOWER(COALESCE(method, '')) = ?")
                params.append(method.lower())
            if include_vendor and vendor and (vendor.lower() != 'all'):
                clauses.append("LOWER(COALESCE(vendor, '')) LIKE ?")
                params.append(f'%{vendor.lower()}%')
            return (clauses, params)
        clauses, params = _filter_parts(include_category=True, include_method=True)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
        if page is None:
            rows = conn.execute(f'SELECT id, name, name_zh, category, check_key, description, method, command, script_id, warning_threshold, critical_threshold, parse_type, expected_value, unit, threshold_direction, vendor, oid, use_admin_creds, created_at, updated_at FROM inspection_items{where} ORDER BY category ASC, name ASC', tuple(params)).fetchall()
            return [dict(r) for r in rows]
        count_row = conn.execute(f'SELECT COUNT(*) AS total FROM inspection_items{where}', tuple(params)).fetchone()
        total = int(count_row['total'] or 0) if count_row else 0
        category_clauses, category_params = _filter_parts(include_category=False, include_method=True)
        category_where = f" WHERE {' AND '.join(category_clauses)}" if category_clauses else ''
        category_rows = conn.execute(f"SELECT COALESCE(category, '') AS facet_value, COUNT(*) AS total FROM inspection_items{category_where} GROUP BY category", tuple(category_params)).fetchall()
        category_counts = {str(row['facet_value'] or ''): int(row['total'] or 0) for row in category_rows}
        method_clauses, method_params = _filter_parts(include_category=True, include_method=False)
        method_where = f" WHERE {' AND '.join(method_clauses)}" if method_clauses else ''
        method_rows = conn.execute(f"SELECT COALESCE(method, '') AS facet_value, COUNT(*) AS total FROM inspection_items{method_where} GROUP BY method", tuple(method_params)).fetchall()
        method_counts = {str(row['facet_value'] or '').strip().upper(): int(row['total'] or 0) for row in method_rows if str(row['facet_value'] or '').strip()}
        vendor_clauses, vendor_params = _filter_parts(include_category=True, include_method=True, include_vendor=False)
        vendor_where = f" WHERE {' AND '.join(vendor_clauses)}" if vendor_clauses else ''
        vendor_rows = conn.execute(f"SELECT COALESCE(vendor, '') AS facet_value, COUNT(*) AS total FROM inspection_items{vendor_where} GROUP BY vendor", tuple(vendor_params)).fetchall()
        vendor_counts = {str(row['facet_value'] or '').strip(): int(row['total'] or 0) for row in vendor_rows if str(row['facet_value'] or '').strip()}
        safe_page_size = min(max(int(page_size or 20), 1), 100)
        offset = (max(int(page or 1), 1) - 1) * safe_page_size
        rows = conn.execute(f'SELECT id, name, name_zh, category, check_key, description, method, command, script_id, warning_threshold, critical_threshold, parse_type, expected_value, unit, threshold_direction, vendor, oid, use_admin_creds, created_at, updated_at FROM inspection_items{where} ORDER BY category ASC, name ASC LIMIT ? OFFSET ?', tuple(params + [safe_page_size, offset])).fetchall()
        return {'items': [dict(row) for row in rows], 'total': total, 'page': max(int(page or 1), 1), 'page_size': safe_page_size, 'total_pages': max(1, (total + safe_page_size - 1) // safe_page_size), 'facets': {'all': sum(category_counts.values()), 'categories': category_counts, 'methods': method_counts, 'vendors': vendor_counts}}
    finally:
        conn.close()

def create_inspection_item(item_data: dict[str, Any]) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        item_id = str(uuid.uuid4())
        now = _beijing_now_iso()
        use_admin = 1 if item_data.get('use_admin_creds') else 0
        conn.execute('INSERT INTO inspection_items\n                (id, name, name_zh, category, check_key, description, method, command,\n                 script_id, warning_threshold, critical_threshold, parse_type, expected_value,\n                 unit, threshold_direction, vendor, oid, use_admin_creds, created_at, updated_at)\n               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (item_id, item_data['name'], item_data['name_zh'], item_data['category'], item_data['check_key'], item_data.get('description', ''), item_data.get('method', 'SNMP'), item_data.get('command', ''), item_data.get('script_id', ''), item_data.get('warning_threshold'), item_data.get('critical_threshold'), item_data.get('parse_type', 'numeric'), item_data.get('expected_value', ''), item_data.get('unit', ''), item_data.get('threshold_direction', 'above'), item_data.get('vendor', ''), item_data.get('oid', ''), use_admin, now, now))
        conn.commit()
        item_data['id'] = item_id
        item_data['created_at'] = now
        item_data['updated_at'] = now
        item_data['use_admin_creds'] = bool(use_admin)
        item_data.setdefault('script_id', '')
        item_data.setdefault('warning_threshold', None)
        item_data.setdefault('critical_threshold', None)
        item_data.setdefault('parse_type', 'numeric')
        item_data.setdefault('expected_value', '')
        item_data.setdefault('unit', '')
        item_data.setdefault('threshold_direction', 'above')
        return item_data
    finally:
        conn.close()

def update_inspection_item(item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        allowed = {'name', 'name_zh', 'category', 'check_key', 'description', 'method', 'command', 'script_id', 'warning_threshold', 'critical_threshold', 'parse_type', 'expected_value', 'unit', 'threshold_direction', 'vendor', 'oid', 'use_admin_creds'}
        sets = []
        params = []
        for k, v in updates.items():
            if k in allowed:
                sets.append(f'{k}=?')
                params.append(int(bool(v)) if k == 'use_admin_creds' else v)
        if not sets:
            return None
        sets.append('updated_at=?')
        params.append(_beijing_now_iso())
        params.append(item_id)
        conn.execute(f"UPDATE inspection_items SET {', '.join(sets)} WHERE id=?", tuple(params))
        conn.commit()
        row = conn.execute('SELECT id, name, name_zh, category, check_key, description, method, command, script_id, warning_threshold, critical_threshold, parse_type, expected_value, unit, threshold_direction, vendor, oid, use_admin_creds, created_at, updated_at FROM inspection_items WHERE id=?', (item_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def delete_inspection_item(item_id: str) -> bool:
    conn = get_db_connection()
    try:
        cursor = conn.execute('DELETE FROM inspection_items WHERE id=?', (item_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()
