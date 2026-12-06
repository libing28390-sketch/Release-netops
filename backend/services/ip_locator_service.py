"""
IP Locator Service — 根据 IP 地址定位设备所在交换机端口。

流程：
1. 从所有具备 L3 能力的设备采集 ARP → 获取 IP→MAC 映射（access 路由器也包含在内）
2. 用 MAC 去当前设备采集 MAC 地址表 → 获取 MAC→Port 映射
3. 只有拿到明确 Access/Edge/Untagged 或 Access VLAN 证据的普通物理端口才结束；
   聚合/Trunk 或接口证据不完整时结合拓扑与 LLDP 找下游，在下游继续查询同一 MAC

性能优化：
- 使用设备端过滤命令（如 show ip arp <ip>）减少数据传输量
- ThreadPoolExecutor 并发 SSH 采集
- ARP 阶段找到目标即取消剩余设备查询
"""

import asyncio
import uuid
import logging
import os
import re
import threading
import time
import ipaddress
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
from datetime import datetime, timezone, timedelta
from typing import Any

from netmiko import ConnectHandler, NetmikoAuthenticationException

from database import get_db_connection, _SERIAL_PK, _USE_PG, init_db
from core.scheduler_lock import acquire_scheduler_lock
from core.crypto import decrypt_credential
from core.tenant_policy import DEFAULT_TENANT_ID
from services.vault_service import resolve_device_credentials
from services.network_access_limiter import limited_connect_handler
from drivers.ssh_compat import build_netmiko_compatibility_kwargs
from core.interface_utils import normalize_interface_name as normalize_canonical_interface_name
from services.operational_data_service import (
    collect_operational_data,
    ROLE_EXCLUDED_CATEGORIES,
    PLATFORM_DEVICE_TYPE_MAP,
)
from services.oui_lookup import lookup_vendor
from core.cmd_cache import get_cached_command, set_cached_command
from services.collection_plan_service import (
    explicit_collector_override,
    filter_devices,
    normalize_device_role,
    parse_collection_policy,
    should_collect,
)
from services.collection_status_service import record_collection_results
from services.collector_sweep_state_service import (
    complete_collector_sweep,
    reserve_collector_sweep_batch,
)
from services.collector_task_queue_service import enqueue_tasks
from services.vlan_discovery_service import (
    is_svi_interface,
    parse_vlan_id_from_interface,
    parse_vlan_values,
)
from services.snmp_collection_policy_service import is_snmp_collection_enabled

# 并发 SSH 连接上限，避免瞬间打开过多连接
# 小规模 (≤10 台) 取 5；中规模动态扩展到 10；大规模上限 15
MAX_SSH_WORKERS_MIN = 5
MAX_SSH_WORKERS_MAX = 15

def normalize_interface_name(name: str) -> str:
    """Use the shared vendor-neutral interface key for locator joins."""
    return normalize_canonical_interface_name(name)


def _calc_ssh_workers(device_count: int) -> int:
    """根据设备数量动态计算并发 SSH worker 数。"""
    if device_count <= 10:
        return max(1, min(MAX_SSH_WORKERS_MIN, device_count))
    return max(1, min(MAX_SSH_WORKERS_MAX, max(MAX_SSH_WORKERS_MIN, device_count // 3)))


def _calc_arp_sweep_workers(device_count: int) -> int:
    """Bound full-table ARP sweep concurrency without changing realtime lookups."""
    return max(1, min(_calc_ssh_workers(device_count), ARP_SWEEP_MAX_WORKERS))

# ARP 缓存：按 target_ip 懒加载，不做全网全量预采集。
# 周期 ARP/FDB 任务默认每 10 分钟执行一次；ARP 缓存至少保留两个扫描周期。
def _configured_interval_seconds(variable: str, default_seconds: int, environ=None) -> int:
    settings = os.environ if environ is None else environ
    try:
        configured = int(settings.get(variable, str(default_seconds)))
    except (TypeError, ValueError):
        configured = default_seconds
    return max(300, configured)


def _endpoint_fact_interval_seconds(environ=None) -> int:
    arp_interval = _configured_interval_seconds('ARP_SWEEP_INTERVAL_SECONDS', 600, environ)
    endpoint_interval = _configured_interval_seconds(
        'ENDPOINT_FACT_INTERVAL_SECONDS', arp_interval, environ,
    )
    # The paired ARP/FDB cycle cannot be less fresh than its configured ARP
    # cadence. A slower legacy endpoint override must not silently lengthen it.
    return min(endpoint_interval, arp_interval)


# Default to the documented 10-minute ARP cadence; cap concurrency below so
# the paired FDB refresh stays bounded on larger inventories.
ARP_SWEEP_INTERVAL_SECONDS = _configured_interval_seconds('ARP_SWEEP_INTERVAL_SECONDS', 600)
ARP_CACHE_TTL_SECONDS = max(ARP_SWEEP_INTERVAL_SECONDS * 2, 600)
ARP_CACHE_MAX_ENTRIES = 5000
ARP_SWEEP_MAX_WORKERS = max(1, min(8, int(os.environ.get('ARP_SWEEP_MAX_WORKERS', '2'))))
ENDPOINT_CACHE_TTL_SECONDS = 600
# ARP and FDB are collected as one bounded endpoint cycle. Keep their default
# schedule aligned; a dedicated endpoint override may make it run faster.
ENDPOINT_FACT_INTERVAL_SECONDS = _endpoint_fact_interval_seconds()
ROUTE_SWEEP_INTERVAL_SECONDS = max(300, int(os.environ.get('ROUTE_SWEEP_INTERVAL_SECONDS', '300')))
ARP_MAX_DEVICES_PER_SWEEP = max(0, int(os.environ.get('ARP_MAX_DEVICES_PER_SWEEP', '500')))

_ARP_L3_ROLES = frozenset({
    'router', 'gateway', 'core', 'dist', 'distribution',
    'aggregation', 'l3switch', 'firewall', 'load-balancer',
})
_ARP_SVI_ROLES = frozenset({'access', 'switch', 'dist', 'distribution', 'aggregation', 'l3switch'})
_ENDPOINT_MAC_TABLE_ROLES = frozenset({
    'access', 'switch', 'core', 'distribution', 'l3switch',
    'access-layer-switch', 'edge', 'edge-switch',
    '接入交换机', '核心交换机', '汇聚交换机', '交换机',
})
_ROUTE_L3_ROLES = frozenset({
    'router', 'gateway', 'core', 'dist', 'distribution',
    'aggregation', 'l3switch', 'firewall', 'load-balancer',
})
_ARP_RETRY_BASE_SECONDS = 300
_ARP_RETRY_MAX_SECONDS = 3600
_ARP_AUTH_RETRY_SECONDS = 3600
_ARP_UNSUPPORTED_RETRY_SECONDS = 86400
_ARP_CIRCUIT_OPEN_AFTER = 5

logger = logging.getLogger(__name__)

_ARP_CACHE_LOCK = threading.Lock()
_ARP_CACHE: dict[str, dict[str, Any]] = {}

_MAC_NORMALIZE_RE = re.compile(r'[.\-:\s]')

# ── 设备端精确过滤命令 ──────────────────────────────
# 每个平台针对 ARP / MAC 的过滤命令模板，{ip} / {mac} 会被替换

# 不具备 ARP 表的平台（服务器/Linux），跳过 ARP 采集，避免超时拖慢整体采集
_ARP_UNSUPPORTED_PLATFORMS = frozenset({
    'linux', 'linux_ssh', 'linux_telnet',
    'windows', 'windows_ssh',
    'paloalto_panos',
})

_TARGETED_ARP_COMMANDS: dict[str, str] = {
    'cisco_ios':    'show ip arp {ip}',
    'cisco_nxos':   'show ip arp {ip}',
    'arista_eos':   'show ip arp {ip}',
    'huawei_vrp':   'display arp | include {ip}',
    'h3c_comware':  'display arp | include {ip}',
    'juniper_junos': 'show arp no-resolve | match {ip}',
    'ruijie_rgos':  'show arp | include {ip}',
}

_TARGETED_MAC_COMMANDS: dict[str, str] = {
    'cisco_ios':    'show mac address-table address {mac}',
    'cisco_nxos':   'show mac address-table address {mac}',
    'arista_eos':   'show mac address-table address {mac}',
    'huawei_vrp':   'display mac-address {mac}',
    'h3c_comware':  'display mac-address {mac}',
    'juniper_junos': 'show ethernet-switching table {mac}',
    'ruijie_rgos':  'show mac address-table address {mac}',
}

# ``_targeted_mac_query`` historically returned only a list.  Keep that
# list-compatible contract for existing callers while attaching structured
# lookup metadata for the IP locator response.  A subclass is used instead of
# changing the return shape so older integrations/tests that compare the
# result directly with a list continue to work.
_MAC_LOOKUP_STATUSES = frozenset({
    'not_attempted', 'disabled', 'unsupported', 'query_failed',
    'not_found', 'found',
})


class _MacQueryRecords(list[dict[str, Any]]):
    """List of MAC records with non-sensitive lookup status metadata."""

    def __init__(
        self,
        records: list[dict[str, Any]] | None = None,
        status: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(records or [])
        self.status: dict[str, Any] = dict(status or {})


class _NeighborQueryRecords(list[dict[str, Any]]):
    """List-compatible neighbor result with non-sensitive collection status."""

    def __init__(
        self,
        records: list[dict[str, Any]] | None = None,
        status: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(records or [])
        self.status: dict[str, Any] = dict(status or {})


class _LocatorSnapshotRecords(list[dict[str, Any]]):
    """Bounded full-table snapshot rows plus their completeness status."""

    def __init__(
        self,
        records: list[dict[str, Any]] | None = None,
        status: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(records or [])
        self.status: dict[str, Any] = dict(status or {})


_LOCATOR_SNAPSHOT_MAX_BYTES = 2_000_000
_LOCATOR_SNAPSHOT_MAX_RECORDS = 20_000
_LOCATOR_SNAPSHOT_TRUNCATION_MARKERS = (
    "--more--",
    "--- more ---",
    "press any key",
    "output truncated",
    "result truncated",
)


def _snapshot_output_size(category: dict[str, Any]) -> tuple[int, str]:
    outputs = [
        str(item.get("output") or "")
        for item in category.get("raw_outputs") or []
        if isinstance(item, dict)
    ]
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


_MAC_NOT_FOUND_MARKERS = (
    'no matching', 'no entry', 'no records', 'table is empty',
    'total entries: 0', 'no mac address found',
)
_MAC_TABLE_HEADER_MARKERS = (
    'mac address', 'mac-address', 'destination address', 'vlan id',
    'port/nickname', 'aging',
)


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

_MAC_TABLE_ENTRY_TYPES = frozenset({
    'dynamic', 'static', 'blackhole', 'black-hole', 'secure',
    'sticky', 'learned', 'self', 'd', 's', 'l',
})


def _looks_like_mac_table_port(token: str) -> bool:
    """Return whether a CLI token looks like a switch MAC-table port."""
    value = str(token or '').strip(' ,;')
    lower = value.lower()
    return bool(
        value
        and any(lower.startswith(prefix) for prefix in _MAC_TABLE_PORT_PREFIXES)
        and any(char.isdigit() for char in lower)
    )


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

    mac_index = next(
        (index for index, token in enumerate(parts) if _MAC_TOKEN_RE.fullmatch(token)),
        None,
    )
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

    return {
        'mac': mac,
        'vlan': vlan,
        'port': port,
        'type': entry_type,
    }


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
    mac_raw = _record_value(
        record,
        'mac', 'mac_address', 'hardware_address', 'destination_address',
        'hardware', 'lladdr',
    )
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

    interface = _record_value(
        record, 'interface', 'intf', 'port', 'local_interface',
        'destination_port',
    )
    normalized = {
        'ip': ip_addr,
        'mac': mac_norm,
        'interface': str(interface or '').strip(),
        'source_device_id': device_info.get('id'),
        'source_device': device_info.get('hostname') or device_info.get('ip_address'),
    }
    vrf_context_status, vrf_value = _explicit_vrf_context(record, device_info)
    context_fallback = {
        'local_context_key': device_info.get('_arp_context_key') or '',
        'local_context_name': device_info.get('_arp_context_name') or '',
    }
    local_context_key, local_context_name = _raw_arp_local_context(record, context_fallback)
    context_type = {
        'explicit_global': 'global',
        'explicit_vrf': 'vrf',
        'unknown': 'unknown',
    }.get(vrf_context_status, 'unknown')
    if context_type == 'global' and not local_context_key:
        local_context_key = str(device_info.get('_arp_context_key') or 'global').strip()
    context_source = str(
        _record_value(record, 'context_source')
        or device_info.get('_arp_context_source')
        or 'cli'
    ).strip().lower()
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


def _explicit_vrf_context(
    record: dict[str, Any], device_info: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Keep an explicit VRF claim separate from a missing/default context."""
    context_status = str(_record_value(record, 'vrf_context_status') or '').strip().lower()
    if context_status in {'explicit_global', 'global'}:
        return 'explicit_global', ''

    raw = _record_value(
        record, 'vrf_id', 'vrf_name', 'vrf', 'vpn_instance', 'routing_instance',
        'virtual_router', 'address_space', 'vrf_context',
    )
    if isinstance(raw, dict):
        raw = raw.get('vrf_id') or raw.get('vrf_name') or raw.get('vrf_context')
    value = str(raw or '').strip()
    if context_status == 'explicit_vrf' and value:
        return 'explicit_vrf', value
    if not value:
        return 'unknown', ''

    platform = str(
        (device_info or {}).get('profile_parser_platform')
        or (device_info or {}).get('platform')
        or ''
    ).strip().lower()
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


def _canonical_endpoint_vrf_key(
    conn, tenant_id: str, vrf_key: tuple[str, str] | None,
) -> tuple[str, str] | None:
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


def endpoint_vlan_vrf_key(
    conn, tenant_id: str, site_id: str, vlan: Any,
) -> tuple[str, str] | None:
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
        if (
            not row['vrf_name']
            or (vrf_tenant_id and vrf_tenant_id != normalized_tenant)
        ):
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


_ARP_OUTPUT_MAC_RE = re.compile(
    r'(?i)(?:[0-9a-f]{4}[.:-]){2}[0-9a-f]{4}|'
    r'(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|'
    r'(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])'
)
_ARP_OUTPUT_IP_RE = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
_ARP_INTERFACE_RE = re.compile(
    r'(?i)^(?:[a-z][a-z0-9-]*(?:[/.:][a-z0-9-]+)+|'
    r'(?:vlan|vlanif|loopback|lo|bvi|bridge)\d+)$'
)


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
            'flags': ''.join(
                flag for flag, pattern in (
                    ('P', r'(?<![a-z])p(?![a-z])'),
                    ('L', r'(?<![a-z])l(?![a-z])'),
                )
                if re.search(pattern, line.lower())
            ),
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


# ── ARP 持久化缓存（数据库 L2 + 内存 L1） ──────────────────────────

import json as _json

def _ensure_arp_cache_table():
    """建表（幂等），在模块加载时调用一次。"""
    init_db()

# 模块加载时建表
try:
    _ensure_arp_cache_table()
except Exception:
    logger.warning("[IPLocator] arp_cache table init deferred")


def _get_cached_arp(target_ip: str) -> dict[str, Any] | None:
    """L1 内存 → L2 配置数据库二级查找。"""
    now_ts = time.time()

    # L1: 内存热缓存
    with _ARP_CACHE_LOCK:
        _prune_memory_cache(now_ts)
        mem = _ARP_CACHE.get(target_ip)
        if mem:
            return dict(mem)

    # L2: 配置数据库持久缓存
    try:
        conn = get_db_connection()
        try:
            row = conn.execute(
                'SELECT mac, vlan_id, arp_source, cached_at, expires_at FROM arp_cache WHERE target_ip = ? AND expires_at > ?',
                (target_ip, now_ts),
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        return None

    if not row:
        return None

    # 回填 L1
    entry = {
        'target_ip': target_ip,
        'mac': row['mac'],
        'vlan': str(row['vlan_id']) if row['vlan_id'] else '',
        'arp_source': _json.loads(row['arp_source'] or '{}'),
        'cached_at': row['cached_at'],
        'created_at_epoch': now_ts,
        'expires_at': row['expires_at'],
    }
    with _ARP_CACHE_LOCK:
        _ARP_CACHE[target_ip] = entry

    return dict(entry)


def _set_cached_arp(target_ip: str, mac: str, arp_source: dict[str, Any] | None):
    """同时写入 L1 内存 + L2 配置数据库。"""
    now_ts = time.time()
    cached_at = _beijing_now_iso()
    expires_at = now_ts + ARP_CACHE_TTL_SECONDS
    source_dict = dict(arp_source or {})
    explicit_vlan_id = _parse_vlan_id(source_dict.get('vlan'))
    vlan_id = explicit_vlan_id or parse_vlan_id_from_interface(source_dict.get('interface'))
    if vlan_id is not None:
        source_dict['vlan'] = str(vlan_id)
        source_dict.setdefault('vlan_source', 'arp_vid' if explicit_vlan_id else 'arp_interface')

    # L1 写入
    entry = {
        'target_ip': target_ip,
        'mac': mac,
        'vlan': str(vlan_id) if vlan_id is not None else '',
        'arp_source': source_dict,
        'cached_at': cached_at,
        'created_at_epoch': now_ts,
        'expires_at': expires_at,
    }
    with _ARP_CACHE_LOCK:
        _ARP_CACHE[target_ip] = entry
        _prune_memory_cache(now_ts)

    # L2 写入（upsert）
    try:
        conn = get_db_connection()
        try:
            conn.execute(
                '''INSERT INTO arp_cache (target_ip, mac, vlan_id, arp_source, cached_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(target_ip) DO UPDATE SET
                       mac = excluded.mac,
                       vlan_id = excluded.vlan_id,
                       arp_source = excluded.arp_source,
                       cached_at = excluded.cached_at,
                       expires_at = excluded.expires_at''',
                (target_ip, mac, vlan_id, _json.dumps(source_dict), cached_at, expires_at),
            )
            
            # Write to arp_table as well
            dev_id = source_dict.get('device_id')
            if not dev_id:
                dev_label = source_dict.get('device')
                if dev_label:
                    d_row = conn.execute("SELECT id FROM devices WHERE hostname = ? OR ip_address = ?", (dev_label, dev_label)).fetchone()
                    if d_row:
                        dev_id = d_row['id']
            if not dev_id:
                d_row = conn.execute("SELECT id FROM devices LIMIT 1").fetchone()
                if d_row:
                    dev_id = d_row['id']
            if dev_id:
                conn.execute("DELETE FROM arp_table WHERE device_id = ? AND ip_address = ?", (dev_id, target_ip))
                conn.execute(
                    '''INSERT INTO arp_table (id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated)
                       VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    (str(uuid.uuid4()), dev_id, target_ip, mac, source_dict.get('interface') or '', vlan_id, cached_at)
                )

            # 顺便清理过期行（轻量级，不阻塞）
            conn.execute('DELETE FROM arp_cache WHERE expires_at <= ?', (now_ts,))
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logger.debug(f"[IPLocator] arp_cache DB write error: {exc}")


def _prune_memory_cache(now_ts: float):
    """清理内存 L1 中过期和超限的条目（需在锁内调用）。"""
    expired_keys = [k for k, v in _ARP_CACHE.items() if float(v.get('expires_at', 0)) <= now_ts]
    for k in expired_keys:
        _ARP_CACHE.pop(k, None)

    if len(_ARP_CACHE) <= ARP_CACHE_MAX_ENTRIES:
        return
    over = len(_ARP_CACHE) - ARP_CACHE_MAX_ENTRIES
    oldest = sorted(
        _ARP_CACHE.items(),
        key=lambda item: float(item[1].get('created_at_epoch', 0.0)),
    )[:over]
    for k, _ in oldest:
        _ARP_CACHE.pop(k, None)


def _load_eligible_devices(
    role_filter: list[str] | None = None,
    diagnostics: dict[str, int] | None = None,
    *,
    allow_snmp_only: bool = False,
    include_snmp_unconfigured: bool = False,
    include_snmp_table_platforms: bool = False,
    tenant_id: str | None = None,
    site_id: str | None = None,
    device_ids: list[str] | None = None,
) -> list[dict]:
    """加载在线采集设备；可选接纳仅配置 SNMP 凭据的设备。

    Callers that need an eligibility explanation may pass ``diagnostics``.
    Ordinary collector calls retain the narrower online-only query.
    """
    conn = get_db_connection()
    try:
        conditions: list[str] = []
        parameters: list[Any] = []
        if diagnostics is None:
            conditions.append("d.status = 'online'")
        if tenant_id is not None:
            conditions.append("d.tenant_id = ?")
            parameters.append(str(tenant_id))
        if site_id is not None:
            conditions.append("(d.site_id = ? OR (COALESCE(d.site_id, '') = '' AND d.site = ?))")
            parameters.extend((str(site_id), str(site_id)))
        if device_ids is not None:
            selected_ids = sorted({str(item) for item in device_ids if item})
            if not selected_ids:
                return []
            conditions.append(f"d.id IN ({','.join('?' for _ in selected_ids)})")
            parameters.extend(selected_ids)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query = (
            "SELECT d.*, p.connection_driver AS profile_connection_driver, "
            "p.platform_code AS profile_platform_code, "
            "p.parser_platform AS profile_parser_platform, "
            "pa.device_role AS physical_asset_device_role "
            "FROM devices d LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id "
            "LEFT JOIN physical_assets pa ON pa.id = d.asset_id"
            f"{where}"
        )
        rows = (
            conn.execute(query, tuple(parameters)).fetchall()
            if parameters
            else conn.execute(query).fetchall()
        )
    finally:
        conn.close()

    counters = {
        'inventory_total': len(rows),
        'not_online': 0,
        'unsupported_platform': 0,
        'no_credentials': 0,
        'role_filtered': 0,
    }
    devices = []
    for r in rows:
        d = dict(r)
        d["connection_driver"] = d.pop("profile_connection_driver", None) or ""
        d["platform_code"] = d.pop("profile_platform_code", None) or ""
        d["parser_platform"] = d.pop("profile_parser_platform", None) or ""
        if str(d.get('status') or '').strip().lower() != 'online':
            counters['not_online'] += 1
            continue
        # The SNMP table sweep probes managed network platforms such as
        # firewalls; legacy targeted lookups keep their narrower platform set.
        platform = str(d.get('platform') or '').lower()
        is_host_platform = platform in {'linux', 'linux_ssh', 'linux_telnet', 'windows', 'windows_ssh'}
        if platform in _ARP_UNSUPPORTED_PLATFORMS and (
            not include_snmp_table_platforms or is_host_platform
        ):
            counters['unsupported_platform'] += 1
            continue
        if role_filter:
            dev_role = (d.get('role') or '').lower().strip()
            if dev_role not in role_filter:
                counters['role_filtered'] += 1
                continue
        creds = resolve_device_credentials(d)
        auth_model = (d.get('auth_model') or 'single').lower()

        # dual 模式：优先用 admin 账号登录（与 operational_data_service 保持一致）
        # Match Playbooks: use the normal account first, then an admin fallback
        # for dual-auth devices whose normal account is unavailable.
        credential_attempts = _credential_attempts(creds, auth_model)
        if not credential_attempts:
            snmp_only_ready = False
            if allow_snmp_only:
                try:
                    snmp_only_ready = bool(
                        (resolve_collector_credentials(d).get('snmp') or {}).get('configured')
                    )
                except Exception:
                    snmp_only_ready = False
            if not snmp_only_ready and not include_snmp_unconfigured:
                counters['no_credentials'] += 1
                continue
            if not snmp_only_ready:
                d['_snmp_not_configured'] = True
            d['_ssh_username'], d['_ssh_password'] = '', ''
            d['_ssh_fallback_credentials'] = []
            d['_ssh_enable'] = ''
            devices.append(d)
            continue
        # 把解析好的登录凭据写回 dict，供 _build_ssh_params 直接使用
        d['_ssh_username'], d['_ssh_password'] = credential_attempts[0]
        d['_ssh_fallback_credentials'] = credential_attempts[1:]
        d['_ssh_enable'] = creds.get('enable_password') or ''
        devices.append(d)
    if diagnostics is not None:
        diagnostics.clear()
        diagnostics.update(counters)
    return devices


def _credential_attempts(creds: dict[str, str], auth_model: str) -> list[tuple[str, str]]:
    """Return ordered SSH credential pairs for a collector connection."""
    pairs = [
        (creds.get('normal_username') or '', creds.get('normal_password') or ''),
    ]
    if auth_model == 'dual':
        pairs.append((creds.get('admin_username') or '', creds.get('admin_password') or ''))

    attempts: list[tuple[str, str]] = []
    for pair in pairs:
        if not all(pair) or pair in attempts:
            continue
        attempts.append(pair)
    return attempts


def _build_ssh_params(device_info: dict) -> dict[str, Any]:
    """构建 netmiko ConnectHandler 参数（轻量版，仅 IP Locator 使用）。"""
    platform = str(device_info.get('platform') or 'cisco_ios').lower()
    device_type = PLATFORM_DEVICE_TYPE_MAP.get(platform, 'cisco_ios')
    # 优先使用 _load_eligible_devices 预解析好的登录凭据（已处理 dual 模式）
    username = device_info.get('_ssh_username') or device_info.get('username') or ''
    password = device_info.get('_ssh_password') or device_info.get('password') or ''
    enable  = device_info.get('_ssh_enable')  or device_info.get('enable_password') or ''
    params = {
        'device_type': device_type,
        'host': device_info.get('ip_address'),
        'username': username,
        'password': password,
        'port': int(device_info.get('port') or device_info.get('management_port') or 22),
        'timeout': 10,
        'session_timeout': 20,
        'fast_cli': platform not in {'huawei_vrp', 'h3c_comware'},
        'global_delay_factor': 1.2 if platform in {'huawei_vrp', 'h3c_comware'} else 0.3,
        'blocking_timeout': 15,
    }
    params.update(
        build_netmiko_compatibility_kwargs(
            profile=device_info.get('ssh_algorithm_profile')
        )
    )
    if enable:
        params['secret'] = enable
    return params


def _send_command(device_info: dict, command: str, force_refresh: bool = False) -> str:
    """SSH 到设备执行单条命令并返回原始输出。

    诊断流程可显式跳过命令缓存；普通定位流程继续使用缓存，避免把
    常规 IP 定位的性能优化误用到实时故障结论上。
    """
    device_ip = device_info.get('ip_address') or device_info.get('hostname') or 'unknown'
    if not force_refresh:
        cached = get_cached_command(device_ip, command)
        if cached is not None:
            return cached

    # The four-stage locator holds an exclusive, PostgreSQL-budgeted session
    # for one device stage. Reuse it at this shared command boundary rather
    # than opening a Netmiko connection for each route/ARP/MAC command.
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
    except Exception:
        active_session = None
    if active_session is not None:
        output = active_session.send_command_text(command, read_timeout=30)
        if not force_refresh:
            set_cached_command(device_ip, command, output)
        return output

    port = int(device_info.get('port') or device_info.get('management_port') or 22)
    from drivers.ssh_compat import is_ssh_port_open
    if not is_ssh_port_open(device_ip, port):
        # A TCP probe is only an early diagnostic hint.  It can race with a
        # device ACL/management-plane state change and, importantly, it does
        # not prove that the subsequent Netmiko connection would fail.  Keep
        # the warning for observability but still attempt the configured
        # connection so callers get the real driver/auth error (and so a
        # mocked driver in tests follows the same path as production).
        logger.warning("SSH port %s is closed/unreachable for %s", port, device_ip)

    credential_attempts = [
        (device_info.get('_ssh_username') or device_info.get('username') or '',
         device_info.get('_ssh_password') or device_info.get('password') or ''),
        *(device_info.get('_ssh_fallback_credentials') or []),
    ]
    credential_attempts = [pair for pair in credential_attempts if all(pair)]
    last_auth_error = None

    for attempt_index, (username, password) in enumerate(credential_attempts):
        attempt_device = dict(device_info)
        attempt_device['_ssh_username'] = username
        attempt_device['_ssh_password'] = password
        conn_params = _build_ssh_params(attempt_device)
        try:
            with limited_connect_handler(attempt_device, ConnectHandler, **conn_params) as client:
                if conn_params.get('secret'):
                    try:
                        client.enable()
                    except Exception:
                        pass
                output = client.send_command(
                    command,
                    cmd_verify=False,
                    strip_prompt=True,
                    strip_command=True,
                    read_timeout=30,
                )
                if not force_refresh:
                    set_cached_command(device_ip, command, output)
                return output
        except NetmikoAuthenticationException as exc:
            last_auth_error = exc
            if attempt_index + 1 < len(credential_attempts):
                logger.warning(
                    "Normal SSH authentication failed for %s; retrying with configured fallback",
                    device_ip,
                )
                continue
            raise

    if last_auth_error:
        raise last_auth_error
    return ""


# ── 精确 ARP 查询 ─────────────────────────────────────

def _targeted_arp_query(
    device_info: dict,
    target_ip: str,
    vrf: str = None,
    force_refresh: bool = False,
) -> dict | None:
    """
    向设备发送精确 ARP 查询命令，仅返回目标 IP 的记录。
    数据量：1 条记录 vs 全表可能上万条。
    支持可选的 vrf 参数，用于在特定的 VRF 虚拟路由上下文中查询 ARP 表。
    失败时回退到全表采集。
    """
    # Registry-bound devices use the published standard action and filter the
    # normalized records locally.  This keeps the locator out of the
    # vendor-specific command and pipe syntax while preserving the legacy
    # targeted-query fallback for unbound/older assets.
    if device_info.get('platform_profile_id'):
        try:
            from services.platform_registry_service import execute_platform_action
            from services.ip_locator_session_pool import get_active_locator_session

            active_session = get_active_locator_session(device_info)

            result = execute_platform_action(
                str(device_info['id']),
                'get_arp_table_vrf' if vrf else 'get_arp_table',
                user={
                    'id': f'ip-locator:{device_info.get("id") or "unknown"}',
                    'username': 'ip-locator',
                    'role': 'Operator',
                    'tenant_id': device_info.get('tenant_id') or '',
                },
                parameters={'vrf': vrf} if vrf else None,
                _session=active_session,
            )
            if result.get('success'):
                for record in result.get('records') or []:
                    normalized = _normalize_arp_record(record, device_info)
                    if normalized and normalized['ip'] == target_ip:
                        return {
                            'ip': target_ip,
                            'mac': normalized['mac'],
                            'mac_display': _format_mac(normalized['mac']),
                            'interface': normalized['interface'],
                            'vlan': normalized.get('vlan', ''),
                            'source_device_id': normalized['source_device_id'],
                            'source_device': normalized['source_device'],
                        }
                return None
        except Exception as exc:
            logger.debug(f"[IPLocator] Registry ARP query failed on {device_info.get('ip_address')}: {exc}")
        # A registry-bound device must not fall back to a vendor-specific
        # targeted command.  Unsupported/failed published actions are an
        # explicit result, not permission to bypass the release boundary.
        return None

    platform = str(device_info.get('platform') or 'cisco_ios').lower()
    
    if vrf:
        if platform in ('cisco_ios', 'cisco_nxos', 'arista_eos', 'ruijie_rgos'):
            cmd_template = 'show ip arp vrf {vrf} {ip}'
        elif platform in ('huawei_vrp', 'h3c_comware'):
            cmd_template = 'display arp vpn-instance {vrf} | include {ip}'
        elif platform in ('juniper_junos',):
            cmd_template = 'show arp table {vrf} no-resolve | match {ip}'
        else:
            cmd_template = _TARGETED_ARP_COMMANDS.get(platform)
    else:
        cmd_template = _TARGETED_ARP_COMMANDS.get(platform)

    if cmd_template:
        try:
            if vrf:
                cmd = cmd_template.format(ip=target_ip, vrf=vrf)
            else:
                cmd = cmd_template.format(ip=target_ip)
            output = _send_command(device_info, cmd, force_refresh=force_refresh)
            for normalized in _parse_arp_output_fallback(output, device_info):
                if normalized['ip'] == target_ip:
                    return {
                        'ip': target_ip,
                        'mac': normalized['mac'],
                        'mac_display': _format_mac(normalized['mac']),
                        'interface': normalized['interface'],
                        'vlan': normalized.get('vlan', ''),
                        'source_device_id': normalized['source_device_id'],
                        'source_device': normalized['source_device'],
                    }
            # 解析输出行，寻找包含目标 IP 的 ARP 条目
            for line in output.splitlines():
                if target_ip not in line:
                    continue
                m = _ARP_LINE_RE.search(line)
                if m and m.group('ip') == target_ip:
                    mac_norm = _normalize_mac(m.group('mac'))
                    if mac_norm:
                        return {
                            'ip': target_ip,
                            'mac': mac_norm,
                            'mac_display': _format_mac(mac_norm),
                            'interface': m.group('intf'),
                            'source_device_id': device_info.get('id'),
                            'source_device': device_info.get('hostname') or device_info.get('ip_address'),
                        }
        except Exception as exc:
            logger.debug(f"[IPLocator] Targeted ARP query failed on {device_info.get('ip_address')}: {exc}")

    # 回退：全表采集 + 搜索
    return _collect_arp_from_device_for_ip(device_info, target_ip, force_refresh=force_refresh)


_ARP_UNSUPPORTED_OUTPUT_MARKERS = (
    'unrecognized command', 'unknown command', 'command not found',
    'not supported', 'unsupported', 'invalid input', 'invalid command',
    'incomplete command', 'wrong parameter', 'too many parameters',
    '% invalid', '% incomplete',
)
_ARP_NOT_FOUND_MARKERS = (
    'no matching arp', 'no arp entry', 'no matching entry',
    'no entry found', 'arp entry not found', 'not found',
    'no matching records', 'table is empty',
)
_ARP_TABLE_HEADER_MARKERS = (
    'internet address', 'ip address', 'protocol address', 'hardware address',
    'arp table', 'address         age',
)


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


def _targeted_arp_query_status(
    device_info: dict,
    target_ip: str,
    vrf: str | None = None,
    force_refresh: bool = True,
) -> dict[str, Any]:
    """Return a structured targeted ARP outcome without broad-table fallback.

    Only a successful targeted command with an explicit empty-table/no-match
    response is eligible for negative caching. Unsupported syntax, failed
    actions, and unrecognized output remain distinct outcomes.
    """
    if device_info.get('platform_profile_id'):
        try:
            from services.platform_registry_service import execute_platform_action
            from services.ip_locator_session_pool import get_active_locator_session

            active_session = get_active_locator_session(device_info)
            action = 'get_arp_table_vrf' if vrf else 'get_arp_table'
            result = execute_platform_action(
                str(device_info.get('id') or ''),
                action,
                user={
                    'id': f'ip-locator:{device_info.get("id") or "unknown"}',
                    'username': 'ip-locator',
                    'role': 'Operator',
                    'tenant_id': device_info.get('tenant_id') or '',
                },
                parameters={'vrf': vrf} if vrf else None,
                _session=active_session,
            )
        except Exception as exc:
            logger.debug(
                "[IPLocator] Registry ARP query failed (%s)",
                type(exc).__name__,
            )
            return {'status': 'query_failed', 'record': None, 'error_code': 'ARP_QUERY_FAILED'}

        error_code = str(result.get('error_code') or '').strip().upper()
        parse_status = str(result.get('parse_status') or '').strip().lower()
        raw_output = str(result.get('raw_output') or '')
        if (
            error_code in {'UNSUPPORTED_ACTION', 'UNSUPPORTED_PLATFORM', 'COMMAND_UNSUPPORTED'}
            or parse_status in {'unsupported', 'unsupported_by_platform'}
            or _arp_output_status(raw_output) == 'unsupported'
        ):
            return {'status': 'unsupported', 'record': None, 'error_code': error_code or 'ARP_UNSUPPORTED'}
        if not result.get('success') or parse_status in {'failed', 'device_error', 'parse_failed', 'timeout'}:
            return {'status': 'query_failed', 'record': None, 'error_code': error_code or 'ARP_QUERY_FAILED'}
        matches = []
        for record in result.get('records') or []:
            normalized = _normalize_arp_record(record, device_info)
            if normalized and normalized['ip'] == target_ip:
                matches.append(normalized)
        unique_matches = {
            (item.get('mac'), item.get('interface'), item.get('vlan')): item
            for item in matches
        }
        if len(unique_matches) > 1:
            return {'status': 'ambiguous', 'record': None, 'records': list(unique_matches.values())}
        if unique_matches:
            return {'status': 'found', 'record': next(iter(unique_matches.values())), 'command': result.get('command') or action}
        output_status = _arp_output_status(raw_output)
        if output_status == 'not_found' or parse_status in {'success', 'complete', 'completed', 'no_records', 'not_found'}:
            return {'status': 'not_found', 'record': None, 'command': result.get('command') or action}
        return {
            'status': 'parse_incomplete',
            'record': None,
            'error_code': error_code or 'ARP_PARSE_INCOMPLETE',
        }

    platform = str(device_info.get('platform') or '').strip().lower()
    if vrf:
        if platform in ('cisco_ios', 'cisco_nxos', 'arista_eos', 'ruijie_rgos'):
            command = 'show ip arp vrf {vrf} {ip}'.format(vrf=vrf, ip=target_ip)
        elif platform in ('huawei_vrp', 'h3c_comware'):
            command = 'display arp vpn-instance {vrf} | include {ip}'.format(vrf=vrf, ip=target_ip)
        elif platform == 'juniper_junos':
            command = 'show arp table {vrf} no-resolve | match {ip}'.format(vrf=vrf, ip=target_ip)
        else:
            template = _TARGETED_ARP_COMMANDS.get(platform)
            command = template.format(ip=target_ip) if template else ''
    else:
        template = _TARGETED_ARP_COMMANDS.get(platform)
        command = template.format(ip=target_ip) if template else ''
    if not command:
        return {'status': 'unsupported', 'record': None, 'error_code': 'ARP_COMMAND_UNSUPPORTED'}
    try:
        output = _send_command(device_info, command, force_refresh=force_refresh)
    except Exception as exc:
        logger.debug("[IPLocator] Targeted ARP query failed (%s)", type(exc).__name__)
        return {'status': 'query_failed', 'record': None, 'error_code': 'ARP_QUERY_FAILED', 'command': command}
    matches = [
        normalized
        for normalized in _parse_arp_output_fallback(str(output or ''), device_info)
        if normalized['ip'] == target_ip
    ]
    unique_matches = {
        (item.get('mac'), item.get('interface'), item.get('vlan')): item
        for item in matches
    }
    if len(unique_matches) > 1:
        return {'status': 'ambiguous', 'record': None, 'records': list(unique_matches.values())}
    if unique_matches:
        return {'status': 'found', 'record': next(iter(unique_matches.values())), 'command': command}
    for line in str(output or '').splitlines():
        match = _ARP_LINE_RE.search(line) if target_ip in line else None
        if match and match.group('ip') == target_ip:
            mac = _normalize_mac(match.group('mac'))
            if mac:
                return {
                    'status': 'found',
                    'record': {
                        'ip': target_ip,
                        'mac': mac,
                        'interface': match.group('intf'),
                        'source_device_id': device_info.get('id'),
                        'source_device': device_info.get('hostname') or device_info.get('ip_address'),
                    },
                    'command': command,
                }
    output_status = _arp_output_status(output)
    return {
        'status': output_status,
        'record': None,
        'error_code': '' if output_status == 'not_found' else f'ARP_{output_status.upper()}',
        'command': command,
    }


def _collect_arp_snapshot(
    device_info: dict,
    vrf: str | None = None,
) -> _LocatorSnapshotRecords:
    """Collect one bounded device-wide ARP snapshot for unsupported filters."""
    selected_vrf = str(vrf or "").strip()
    if selected_vrf and selected_vrf.lower() != "default" and not device_info.get("platform_profile_id"):
        return _LocatorSnapshotRecords(
            [],
            {"status": "unsupported", "error_code": "ARP_VRF_SNAPSHOT_UNSUPPORTED"},
        )
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
        if selected_vrf and selected_vrf.lower() != "default":
            from services.platform_registry_service import execute_platform_action

            action_result = execute_platform_action(
                str(device_info.get("id") or ""),
                "get_arp_table_vrf",
                user={
                    "id": f'ip-locator:{device_info.get("id") or "unknown"}',
                    "username": "ip-locator",
                    "role": "Operator",
                    "tenant_id": device_info.get("tenant_id") or "",
                },
                parameters={"vrf": selected_vrf},
                _session=active_session,
            )
            category = {
                "success": bool(action_result.get("success")),
                "error_code": action_result.get("error_code") or "",
                "parse_status": action_result.get("parse_status") or "",
                "records": action_result.get("records") or [],
                "raw_outputs": [{"output": action_result.get("raw_output") or ""}],
            }
        else:
            payload = collect_operational_data(
                device_info,
                categories=["arp"],
                policy_override_categories={"arp"},
                _connection_session=active_session.legacy_client() if active_session else None,
                _platform_action_session=active_session,
            )
            category = next(
                (item for item in payload.get("categories", []) if item.get("key") == "arp"),
                None,
            )
            if category is None:
                return _LocatorSnapshotRecords(
                    [],
                    {"status": "unsupported", "error_code": "ARP_TABLE_UNSUPPORTED"},
                )
    except Exception as exc:
        logger.debug("[IPLocator] ARP snapshot collection failed (%s)", type(exc).__name__)
        return _LocatorSnapshotRecords(
            [],
            {"status": "query_failed", "error_code": "ARP_SNAPSHOT_FAILED"},
        )

    error_code = str(category.get("error_code") or "").strip().upper()
    parse_status = str(category.get("parse_status") or "").strip().lower()
    raw_size, raw_output = _snapshot_output_size(category)
    if (
        error_code in {"UNSUPPORTED_ACTION", "UNSUPPORTED_PLATFORM"}
        or parse_status == "unsupported_by_platform"
        or _arp_output_status(raw_output) == "unsupported"
    ):
        return _LocatorSnapshotRecords(
            [],
            {"status": "unsupported", "error_code": error_code or "ARP_TABLE_UNSUPPORTED"},
        )
    if not category.get("success") or parse_status in {"failed", "device_error", "timeout"}:
        return _LocatorSnapshotRecords(
            [],
            {"status": "query_failed", "error_code": error_code or "ARP_SNAPSHOT_FAILED"},
        )
    if raw_size > _LOCATOR_SNAPSHOT_MAX_BYTES or any(
        marker in raw_output.lower() for marker in _LOCATOR_SNAPSHOT_TRUNCATION_MARKERS
    ):
        return _LocatorSnapshotRecords(
            [],
            {"status": "parse_incomplete", "error_code": "ARP_SNAPSHOT_TRUNCATED"},
        )

    records: list[dict[str, Any]] = []
    for record in category.get("records") or []:
        normalized = _normalize_arp_record(record, device_info)
        if normalized:
            records.append(normalized)
    if not records and raw_output:
        records = _parse_arp_output_fallback(raw_output, device_info)
    if len(records) > _LOCATOR_SNAPSHOT_MAX_RECORDS:
        return _LocatorSnapshotRecords(
            [],
            {"status": "parse_incomplete", "error_code": "ARP_SNAPSHOT_RECORD_LIMIT"},
        )
    if records:
        return _LocatorSnapshotRecords(
            records,
            {"status": "found", "record_count": len(records), "coverage": "full"},
        )
    if _arp_output_status(raw_output) == "not_found" or parse_status in {
        "success", "matched", "complete", "completed", "no_records",
    }:
        return _LocatorSnapshotRecords([], {"status": "not_found", "coverage": "full"})
    return _LocatorSnapshotRecords(
        [],
        {"status": "parse_incomplete", "error_code": "ARP_SNAPSHOT_PARSE_INCOMPLETE"},
    )


def _collect_arp_from_device_for_ip(
    device_info: dict,
    target_ip: str,
    force_refresh: bool = False,
) -> dict | None:
    """全表采集 ARP 并搜索目标 IP（回退路径），找到即返回，不继续解析剩余记录。"""
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
        payload = collect_operational_data(
            device_info,
            categories=['arp'],
            policy_override_categories={'arp'} if device_info.get('_arp_policy_override') else None,
            _connection_session=active_session.legacy_client() if active_session else None,
            _platform_action_session=active_session,
        )
    except Exception as exc:
        logger.debug(f"[IPLocator] ARP collect failed on {device_info.get('ip_address')}: {exc}")
        return None

    for cat in payload.get('categories', []):
        if cat.get('key') == 'arp' and cat.get('success'):
            for rec in cat.get('records', []):
                normalized = _normalize_arp_record(rec, device_info)
                if not normalized:
                    continue
                ip_addr = normalized['ip']
                if ip_addr != target_ip:
                    continue
                return {
                    'ip': target_ip,
                    'mac': normalized['mac'],
                    'mac_display': _format_mac(normalized['mac']),
                    'interface': normalized['interface'],
                    'vlan': normalized.get('vlan', ''),
                    'source_device_id': normalized['source_device_id'],
                    'source_device': normalized['source_device'],
                }

            # TextFSM is preferred, but a vendor output variant must not make
            # an otherwise valid ARP row disappear from the locator.
            for raw_output in cat.get('raw_outputs') or []:
                for normalized in _parse_arp_output_fallback(raw_output.get('output', ''), device_info):
                    if normalized['ip'] == target_ip:
                        return {
                            'ip': target_ip,
                            'mac': normalized['mac'],
                            'mac_display': _format_mac(normalized['mac']),
                            'interface': normalized['interface'],
                            'vlan': normalized.get('vlan', ''),
                            'source_device_id': normalized['source_device_id'],
                            'source_device': normalized['source_device'],
                        }
    return None


# ── 精确 MAC 查询 ─────────────────────────────────────

def _targeted_mac_query(
    device_info: dict,
    target_mac: str,
    force_refresh: bool = False,
    allow_full_table_fallback: bool = True,
) -> list[dict]:
    """
    向设备发送精确 MAC 地址表查询命令。
    target_mac 为 12 位 hex（无分隔符），函数内部转为设备所需格式。
    """
    # Role defaults describe background collection, not whether a switch can
    # answer a user-requested MAC query. Respect only an explicit opt-out here.
    if explicit_collector_override(device_info, "mac_table") is False:
        logger.debug(
            "[IPLocator] Skip MAC lookup for %s: mac_table is disabled by the device collection plan",
            device_info.get("hostname") or device_info.get("id"),
        )
        return _mac_query_result(
            device_info,
            [],
            'disabled',
            reason='MAC 表查询未在设备采集策略中开启',
            error_code='MAC_TABLE_DISABLED',
        )
    if device_info.get('platform_profile_id'):
        command = 'get_mac_table'
        try:
            from services.platform_registry_service import execute_platform_action
            from services.ip_locator_session_pool import get_active_locator_session

            active_session = get_active_locator_session(device_info)

            result = execute_platform_action(
                str(device_info['id']),
                command,
                user={
                    'id': f'ip-locator:{device_info.get("id") or "unknown"}',
                    'username': 'ip-locator',
                    'role': 'Operator',
                    'tenant_id': device_info.get('tenant_id') or '',
                },
                _session=active_session,
            )
            records = []
            if result.get('success'):
                for record in result.get('records') or []:
                    mac_norm = _normalize_mac(str(_record_value(
                        record, 'mac', 'mac_address', 'destination_address', 'hardware_address'
                    ) or ''))
                    if mac_norm != target_mac:
                        continue
                    port_field = _record_value(record, 'interface', 'destination_port', 'port')
                    vlan = _record_value(record, 'vlan', 'vlan_id', 'vid')
                    records.append({
                        'mac': mac_norm,
                        'port': str(port_field or '').strip(),
                        'vlan': str(vlan or '').strip(),
                        'vlan_source': 'mac_table',
                        'type': _record_value(record, 'type', 'entry_type'),
                        'switch_id': device_info.get('id'),
                        'switch_name': device_info.get('hostname') or device_info.get('ip_address'),
                    })
                # A published action may execute successfully while its
                # versioned template returns no normalized records.  Reuse
                # the conservative row parser against the retained raw
                # output before declaring the MAC absent.
                if not records and result.get('raw_output'):
                    records = _parse_mac_output(
                        str(result.get('raw_output') or ''),
                        target_mac,
                        device_info,
                    )
            if records:
                return _mac_query_result(
                    device_info,
                    records,
                    'found',
                    command=str(result.get('command') or command),
                    reason='MAC 表已命中目标地址',
                )
            parse_status = str(result.get('parse_status') or '').strip().lower()
            error_code = str(result.get('error_code') or '').strip()
            error_text = str(result.get('error') or '')
            if (
                error_code == 'UNSUPPORTED_ACTION'
                or parse_status == 'unsupported_by_platform'
                or _mac_output_is_unsupported(error_text)
            ):
                return _mac_query_result(
                    device_info,
                    [],
                    'unsupported',
                    command=str(result.get('command') or command),
                    reason='当前平台没有可用的 MAC 表查询动作',
                    error_code=error_code or 'UNSUPPORTED_ACTION',
                )
            if not result.get('success') or parse_status in {'failed', 'device_error'}:
                return _mac_query_result(
                    device_info,
                    [],
                    'query_failed',
                    command=str(result.get('command') or command),
                    reason='MAC 表查询或解析失败',
                    error_code=error_code or 'MAC_QUERY_FAILED',
                )
            empty_status = _mac_output_status(str(result.get('raw_output') or error_text))
            if empty_status == 'unsupported':
                return _mac_query_result(
                    device_info,
                    [],
                    'unsupported',
                    command=str(result.get('command') or command),
                    reason='设备拒绝或不支持 MAC 表查询',
                    error_code=error_code or 'MAC_COMMAND_UNSUPPORTED',
                )
            if empty_status == 'not_found' or parse_status in {'matched', 'success', 'complete', 'completed', 'no_records'}:
                return _mac_query_result(
                    device_info,
                    [],
                    'not_found',
                    command=str(result.get('command') or command),
                    reason='已查询 MAC 表，但未找到目标地址',
                    error_code='MAC_NOT_FOUND',
                )
            return _mac_query_result(
                device_info,
                [],
                'parse_incomplete' if empty_status == 'parse_incomplete' else 'query_failed',
                command=str(result.get('command') or command),
                reason='MAC 表输出无法确认目标状态',
                error_code='MAC_PARSE_INCOMPLETE' if empty_status == 'parse_incomplete' else 'MAC_QUERY_FAILED',
            )
        except Exception as exc:
            logger.debug(f"[IPLocator] Registry MAC query failed on {device_info.get('ip_address')}: {exc}")
            return _mac_query_result(
                device_info,
                [],
                'query_failed',
                command=command,
                reason='MAC 表查询执行失败',
                error_code='MAC_QUERY_FAILED',
            )

    platform = str(device_info.get('platform') or 'cisco_ios').lower()
    cmd_template = _TARGETED_MAC_COMMANDS.get(platform)

    if cmd_template:
        cmd = ''
        try:
            # 转为设备可识别的 MAC 格式
            mac_formatted = _format_mac(target_mac)  # xxxx.xxxx.xxxx (Cisco)
            if platform in ('huawei_vrp', 'h3c_comware'):
                # Huawei/H3C 使用 xxxx-xxxx-xxxx
                mac_formatted = f'{target_mac[0:4]}-{target_mac[4:8]}-{target_mac[8:12]}'
            elif platform == 'juniper_junos':
                # Juniper 使用 xx:xx:xx:xx:xx:xx
                mac_formatted = ':'.join(target_mac[i:i+2] for i in range(0, 12, 2))

            cmd = cmd_template.format(mac=mac_formatted)
            output = _send_command(device_info, cmd, force_refresh=force_refresh)
            records = _parse_mac_output(output, target_mac, device_info)
            if records:
                return _mac_query_result(
                    device_info,
                    records,
                    'found',
                    command=cmd,
                    reason='MAC 表已命中目标地址',
                )
            output_status = _mac_output_status(output)
            if output_status == "unsupported":
                return _mac_query_result(
                    device_info,
                    [],
                    'unsupported',
                    command=cmd,
                    reason='设备拒绝或不支持该 MAC 表查询命令',
                    error_code='MAC_COMMAND_UNSUPPORTED',
                )
            if output_status == "not_found":
                return _mac_query_result(
                    device_info,
                    [],
                    'not_found',
                    command=cmd,
                    reason='已查询 MAC 表，但未找到目标地址',
                    error_code='MAC_NOT_FOUND',
                )
            return _mac_query_result(
                device_info,
                [],
                'parse_incomplete' if output_status == 'parse_incomplete' else 'query_failed',
                command=cmd,
                reason='MAC 表输出无法确认目标状态',
                error_code='MAC_PARSE_INCOMPLETE' if output_status == 'parse_incomplete' else 'MAC_QUERY_FAILED',
            )
        except Exception as exc:
            logger.debug(f"[IPLocator] Targeted MAC query failed on {device_info.get('ip_address')}: {exc}")
            if not allow_full_table_fallback:
                return _mac_query_result(
                    device_info,
                    [],
                    'query_failed',
                    command=cmd,
                    reason='MAC 表精确查询执行失败',
                    error_code='MAC_QUERY_FAILED',
                )
            # Preserve the historical full-table fallback for platforms whose
            # targeted syntax/transport is unavailable.  If it yields data,
            # the caller still receives a successful ``found`` status;
            # otherwise retain the execution failure as the primary reason.
            fallback = _collect_mac_from_device_for_mac(
                device_info,
                target_mac,
                force_refresh=force_refresh,
            )
            if fallback:
                return fallback
            return _mac_query_result(
                device_info,
                [],
                'query_failed',
                command=cmd,
                reason='MAC 表查询执行失败',
                error_code='MAC_QUERY_FAILED',
            )

    if not allow_full_table_fallback:
        return _mac_query_result(
            device_info,
            [],
            'unsupported',
            reason='平台没有目标 MAC 精确查询命令',
            error_code='MAC_COMMAND_UNSUPPORTED',
        )
    # Legacy callers retain their historical full-table fallback. The V2
    # trace uses a shared, bounded full snapshot task instead.
    return _collect_mac_from_device_for_mac(device_info, target_mac, force_refresh=force_refresh)


def _parse_mac_output(output: str, target_mac: str, device_info: dict) -> list[dict]:
    """解析 MAC 表输出，提取匹配目标 MAC 的记录。"""
    records = []
    for line in output.splitlines():
        parsed = _parse_mac_table_line(line)
        if not parsed or parsed['mac'] != target_mac:
            continue
        records.append({
            'mac': parsed['mac'],
            'port': parsed['port'],
            'vlan': parsed['vlan'],
            'vlan_source': 'mac_table',
            'type': parsed['type'],
            'switch_id': device_info.get('id'),
            'switch_name': device_info.get('hostname') or device_info.get('ip_address'),
        })
    return records


def _collect_mac_from_device_for_mac(
    device_info: dict,
    target_mac: str,
    force_refresh: bool = False,
) -> list[dict]:
    """全表采集 MAC 地址表并过滤目标 MAC（回退路径）。"""
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
        payload = collect_operational_data(
            device_info,
            categories=['mac_table'],
            _connection_session=active_session.legacy_client() if active_session else None,
            _platform_action_session=active_session,
        )
    except Exception as exc:
        logger.debug(f"[IPLocator] MAC collect failed on {device_info.get('ip_address')}: {exc}")
        return _mac_query_result(
            device_info,
            [],
            'query_failed',
            reason='MAC 表全表采集执行失败',
            error_code='MAC_QUERY_FAILED',
        )

    records = []
    mac_category = next(
        (cat for cat in payload.get('categories', []) if cat.get('key') == 'mac_table'),
        None,
    )
    if mac_category is None:
        return _mac_query_result(
            device_info,
            [],
            'unsupported',
            reason='当前平台未配置 MAC 表采集能力',
            error_code='MAC_TABLE_UNSUPPORTED',
        )

    if not mac_category.get('success'):
        parse_status = str(mac_category.get('parse_status') or '').strip().lower()
        error_code = str(mac_category.get('error_code') or '').strip()
        status = 'unsupported' if (
            error_code == 'UNSUPPORTED_ACTION' or parse_status == 'unsupported_by_platform'
        ) else 'query_failed'
        return _mac_query_result(
            device_info,
            [],
            status,
            command=', '.join(mac_category.get('commands') or []),
            reason='当前平台不支持 MAC 表采集' if status == 'unsupported' else 'MAC 表全表采集失败',
            error_code=error_code or (
                'MAC_TABLE_UNSUPPORTED' if status == 'unsupported' else 'MAC_QUERY_FAILED'
            ),
        )

    for rec in mac_category.get('records', []):
        mac_raw = rec.get('destination_address', '') or rec.get('mac_address', '') or rec.get('mac', '')
        mac_norm = _normalize_mac(mac_raw)
        if mac_norm != target_mac:
            continue
        port_field = rec.get('destination_port', '') or rec.get('port', '') or rec.get('interface', '')
        if isinstance(port_field, list):
            port_field = port_field[0] if port_field else ''
        vlan = rec.get('vlan_id', '') or rec.get('vlan', '')
        records.append({
            'mac': mac_norm,
            'port': str(port_field or '').strip(),
            'vlan': str(vlan).strip(),
            'vlan_source': 'mac_table',
            'type': rec.get('type', ''),
            'switch_id': device_info.get('id'),
            'switch_name': device_info.get('hostname') or device_info.get('ip_address'),
        })

    # TextFSM/parser variants must not erase an otherwise valid MAC row.  The
    # raw output is already retained by the operational collector, so parsing
    # it here does not require a second device session.
    if not records:
        for raw_item in mac_category.get('raw_outputs') or []:
            if not isinstance(raw_item, dict):
                continue
            for line in str(raw_item.get('output') or '').splitlines():
                parsed = _parse_mac_table_line(line)
                if not parsed or parsed['mac'] != target_mac:
                    continue
                records.append({
                    'mac': parsed['mac'],
                    'port': parsed['port'],
                    'vlan': parsed['vlan'],
                    'vlan_source': 'mac_table',
                    'type': parsed['type'],
                    'switch_id': device_info.get('id'),
                    'switch_name': device_info.get('hostname') or device_info.get('ip_address'),
                })
                break
            if records:
                break

    if records:
        return _mac_query_result(
            device_info,
            records,
            'found',
            command=', '.join(mac_category.get('commands') or []),
            reason='MAC 表已命中目标地址',
        )

    raw_output = '\n'.join(
        str(item.get('output') or '')
        for item in mac_category.get('raw_outputs') or []
        if isinstance(item, dict)
    )
    parse_status = str(mac_category.get('parse_status') or '').strip().lower()
    if _mac_output_is_unsupported(raw_output) or parse_status == 'unsupported_by_platform':
        return _mac_query_result(
            device_info,
            [],
            'unsupported',
            command=', '.join(mac_category.get('commands') or []),
            reason='设备不支持 MAC 表查询或拒绝该命令',
            error_code='MAC_TABLE_UNSUPPORTED',
        )
    if parse_status in {'failed', 'device_error'}:
        return _mac_query_result(
            device_info,
            [],
            'query_failed',
            command=', '.join(mac_category.get('commands') or []),
            reason='MAC 表解析失败',
            error_code='MAC_PARSE_FAILED',
        )
    return _mac_query_result(
        device_info,
        [],
        'not_found',
        command=', '.join(mac_category.get('commands') or []),
        reason='已查询 MAC 表，但未找到目标地址',
        error_code='MAC_NOT_FOUND',
    )


def _collect_mac_table_snapshot(device_info: dict) -> _LocatorSnapshotRecords:
    """Collect one bounded full MAC table for V2 snapshot sharing."""
    if explicit_collector_override(device_info, "mac_table") is False:
        return _LocatorSnapshotRecords(
            [],
            {"status": "disabled", "error_code": "MAC_TABLE_DISABLED"},
        )
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
        payload = collect_operational_data(
            device_info,
            categories=["mac_table"],
            _connection_session=active_session.legacy_client() if active_session else None,
            _platform_action_session=active_session,
        )
    except Exception as exc:
        logger.debug("[IPLocator] MAC snapshot collection failed (%s)", type(exc).__name__)
        return _LocatorSnapshotRecords(
            [],
            {"status": "query_failed", "error_code": "MAC_SNAPSHOT_FAILED"},
        )

    category = next(
        (item for item in payload.get("categories", []) if item.get("key") == "mac_table"),
        None,
    )
    if category is None:
        return _LocatorSnapshotRecords(
            [],
            {"status": "unsupported", "error_code": "MAC_TABLE_UNSUPPORTED"},
        )
    error_code = str(category.get("error_code") or "").strip().upper()
    parse_status = str(category.get("parse_status") or "").strip().lower()
    raw_size, raw_output = _snapshot_output_size(category)
    if (
        error_code in {"UNSUPPORTED_ACTION", "UNSUPPORTED_PLATFORM"}
        or parse_status == "unsupported_by_platform"
        or _mac_output_is_unsupported(raw_output)
    ):
        return _LocatorSnapshotRecords(
            [],
            {"status": "unsupported", "error_code": error_code or "MAC_TABLE_UNSUPPORTED"},
        )
    if not category.get("success") or parse_status in {"failed", "device_error", "timeout"}:
        return _LocatorSnapshotRecords(
            [],
            {"status": "query_failed", "error_code": error_code or "MAC_SNAPSHOT_FAILED"},
        )
    if raw_size > _LOCATOR_SNAPSHOT_MAX_BYTES or any(
        marker in raw_output.lower() for marker in _LOCATOR_SNAPSHOT_TRUNCATION_MARKERS
    ):
        return _LocatorSnapshotRecords(
            [],
            {"status": "parse_incomplete", "error_code": "MAC_SNAPSHOT_TRUNCATED"},
        )

    records: list[dict[str, Any]] = []
    for item in category.get("records") or []:
        mac = _normalize_mac(str(
            item.get("destination_address")
            or item.get("mac_address")
            or item.get("mac")
            or ""
        ))
        if not mac:
            continue
        port = item.get("destination_port") or item.get("port") or item.get("interface") or ""
        if isinstance(port, (list, tuple)):
            port = port[0] if port else ""
        records.append({
            "mac": mac,
            "port": str(port or "").strip(),
            "vlan": str(item.get("vlan_id") or item.get("vlan") or "").strip(),
            "vlan_source": "mac_table",
            "type": str(item.get("type") or item.get("entry_type") or "").strip(),
            "switch_id": device_info.get("id"),
            "switch_name": device_info.get("hostname") or device_info.get("ip_address"),
        })
    if not records and raw_output:
        for line in raw_output.splitlines():
            parsed = _parse_mac_table_line(line)
            if not parsed:
                continue
            records.append({
                "mac": parsed["mac"],
                "port": parsed["port"],
                "vlan": parsed["vlan"],
                "vlan_source": "mac_table",
                "type": parsed["type"],
                "switch_id": device_info.get("id"),
                "switch_name": device_info.get("hostname") or device_info.get("ip_address"),
            })
    if len(records) > _LOCATOR_SNAPSHOT_MAX_RECORDS:
        return _LocatorSnapshotRecords(
            [],
            {"status": "parse_incomplete", "error_code": "MAC_SNAPSHOT_RECORD_LIMIT"},
        )
    if records:
        return _LocatorSnapshotRecords(
            records,
            {"status": "found", "record_count": len(records), "coverage": "full"},
        )
    lowered = raw_output.lower()
    if _mac_output_status(raw_output) == "not_found" or any(marker in lowered for marker in (
        "no matching", "no entry", "no records", "table is empty", "total entries: 0",
    )):
        return _LocatorSnapshotRecords([], {"status": "not_found", "coverage": "full"})
    if parse_status in {"matched", "success", "complete", "completed", "no_records"}:
        return _LocatorSnapshotRecords([], {"status": "not_found", "coverage": "full"})
    return _LocatorSnapshotRecords(
        [],
        {"status": "parse_incomplete", "error_code": "MAC_SNAPSHOT_PARSE_INCOMPLETE"},
    )


def _collect_lldp_from_device(device_info: dict) -> list[dict]:
    """Collect LLDP neighbor evidence from one device."""
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        active_session = get_active_locator_session(device_info)
        # IP Locator is an explicit, user-triggered path lookup. It must be
        # able to validate a live uplink even when the background collection
        # plan leaves LLDP disabled for an access-role switch. This does not
        # change the scheduler's collection-plan decision.
        payload = collect_operational_data(
            device_info,
            categories=['neighbors'],
            policy_override_categories={'neighbors'},
            _connection_session=active_session.legacy_client() if active_session else None,
            _platform_action_session=active_session,
        )
    except Exception as exc:
        logger.debug(f"[IPLocator] LLDP collect failed on {device_info.get('ip_address')}: {exc}")
        return _NeighborQueryRecords([], {"status": "query_failed", "error_code": "NEIGHBOR_QUERY_FAILED"})

    records = []
    category = next(
        (cat for cat in payload.get('categories', []) if cat.get('key') == 'neighbors'),
        None,
    )
    if category is None:
        return _NeighborQueryRecords([], {"status": "unsupported", "error_code": "NEIGHBOR_ACTION_UNSUPPORTED"})
    parse_status = str(category.get('parse_status') or '').strip().lower()
    error_code = str(category.get('error_code') or '').strip().upper()
    if not category.get('success'):
        status = (
            'unsupported'
            if error_code in {'UNSUPPORTED_ACTION', 'UNSUPPORTED_PLATFORM'}
            or parse_status == 'unsupported_by_platform'
            else 'query_failed'
        )
        return _NeighborQueryRecords(
            [],
            {
                "status": status,
                "error_code": error_code or ("NEIGHBOR_UNSUPPORTED" if status == "unsupported" else "NEIGHBOR_QUERY_FAILED"),
            },
        )
    for rec in category.get('records', []):
        local_intf = rec.get('local_interface', '') or rec.get('interface', '')
        neighbor = rec.get('neighbor', '') or rec.get('neighbor_name', '') or rec.get('system_name', '')
        neighbor_port = rec.get('neighbor_interface', '') or rec.get('neighbor_port', '') or rec.get('port_id', '')
        neighbor_ip = rec.get('neighbor_ip', '') or rec.get('management_address', '') or rec.get('management_ip', '')
        if local_intf:
            normalized_neighbor = {
                'local_interface': str(local_intf).strip(),
                'neighbor': str(neighbor).strip(),
                'neighbor_port': str(neighbor_port).strip(),
                'neighbor_ip': str(neighbor_ip).strip(),
            }
            protocol = str(rec.get('protocol') or rec.get('source') or '').strip()
            if protocol:
                normalized_neighbor['protocol'] = protocol
            records.append(normalized_neighbor)
    return _NeighborQueryRecords(
        records,
        {"status": "found" if records else "not_found", "record_count": len(records)},
    )


_TRACE_AGGREGATION_TYPES = frozenset({
    'port_channel', 'port-channel', 'lag', 'aggregation', 'eth_trunk', 'eth-trunk',
})
_TRACE_AGGREGATION_NAME_RE = re.compile(r'^(?:bagg|ragg|po|be|eth-trunk)\d*$')
_TRACE_ACCESS_MODES = frozenset({'access', 'edge', 'untagged'})
_TRACE_PHYSICAL_TYPES = frozenset({'physical', 'ethernet', 'ethernet_port', 'port', 'access'})


def _trace_interface_is_aggregation(interface_row: dict[str, Any]) -> bool:
    """Return whether an inventory interface represents a logical bundle."""
    interface_type = str(interface_row.get('interface_type') or '').strip().lower()
    if interface_type in _TRACE_AGGREGATION_TYPES:
        return True
    return bool(_TRACE_AGGREGATION_NAME_RE.fullmatch(
        normalize_interface_name(interface_row.get('interface_name') or '').lower()
    ))


def _trace_aggregation_number(value: Any) -> str:
    """Extract the numeric bundle id from a normalized interface name."""
    match = re.search(r'(\d+)$', normalize_interface_name(str(value or '')).lower())
    return match.group(1) if match else ''


def _trace_access_evidence(interface_row: dict[str, Any]) -> list[str]:
    """Return positive evidence that a physical interface is an access port.

    ``interfaces.switchport_mode`` defaults to ``access`` and several
    collectors use that value as a placeholder until VLAN discovery runs.
    Therefore the mode alone is not enough to terminate a path trace.  A
    configured access VLAN is authoritative; ``edge``/``untagged`` are
    explicit non-default modes and are also safe positive evidence.
    """
    interface_type = str(interface_row.get('interface_type') or '').strip().lower()
    if interface_type not in _TRACE_PHYSICAL_TYPES or _trace_interface_is_aggregation(interface_row):
        return []

    mode = str(interface_row.get('switchport_mode') or '').strip().lower()
    if mode not in _TRACE_ACCESS_MODES:
        return []

    evidence: list[str] = []
    access_vlan = interface_row.get('access_vlan')
    if _parse_vlan_id(access_vlan) is not None:
        evidence.append('access_vlan')

    if mode in {'edge', 'untagged'}:
        evidence.append(f'switchport_mode:{mode}')
    return evidence


def _trace_observation_not_older(candidate: Any, baseline: Any) -> bool:
    """Compare two optional observation timestamps without guessing on parse failure."""
    candidate_text = str(candidate or '').strip()
    baseline_text = str(baseline or '').strip()
    if not candidate_text:
        return False
    if not baseline_text:
        return True
    try:
        candidate_at = datetime.fromisoformat(candidate_text.replace('Z', '+00:00'))
        baseline_at = datetime.fromisoformat(baseline_text.replace('Z', '+00:00'))
        if candidate_at.tzinfo is None:
            candidate_at = candidate_at.replace(tzinfo=timezone.utc)
        if baseline_at.tzinfo is None:
            baseline_at = baseline_at.replace(tzinfo=timezone.utc)
        return candidate_at >= baseline_at
    except (TypeError, ValueError, OverflowError):
        return False


def _trace_observation_age_seconds(value: Any) -> float | None:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        observed_at = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None


def _trace_identity_confirms_access_terminal(identity: dict[str, Any]) -> bool:
    """Return whether an interface identity is safe to use as a terminal port."""
    return bool(
        identity.get('has_interface_record')
        and identity.get('is_physical')
        and identity.get('is_access')
        and not identity.get('is_aggregation')
        and not identity.get('is_trunk')
    )


def _load_trace_port_identity(
    conn,
    device_id: str,
    port: str,
    vlan_id: Any = None,
) -> dict[str, Any]:
    """Expand a MAC-table port into its logical bundle and physical members.

    The MAC table may report ``BAGG15`` while topology discovery persists the
    link with the aggregation interface id, the raw ``Bridge-Aggregation15``
    name, or only the physical member in ``members_json``.  A trace must use
    all of those identities when joining the two evidence sources.
    """
    requested_name = str(port or '').strip()
    requested_norm = normalize_interface_name(requested_name).lower()
    identity: dict[str, Any] = {
        'requested_port': requested_name,
        'requested_norm': requested_norm,
        'port_norms': {requested_norm} if requested_norm else set(),
        'port_names': {requested_name.lower()} if requested_name else set(),
        'interface_ids': set(),
        'has_interface_record': False,
        'is_aggregation': bool(_TRACE_AGGREGATION_NAME_RE.fullmatch(requested_norm)),
        'is_trunk': False,
        'is_physical': False,
        'is_access': False,
        'access_evidence': [],
        'logical_interface_ids': set(),
        'member_interface_ids': set(),
        'vlan_port_observation': None,
    }

    try:
        rows = [dict(row) for row in conn.execute(
            '''SELECT id, device_id, interface_name, interface_type,
                      parent_interface_id, channel_group, switchport_mode,
                      access_vlan, last_seen
               FROM interfaces WHERE device_id = ?''',
            (device_id,),
        ).fetchall()]
    except Exception as exc:
        logger.debug('[IPLocator] trace interface inventory lookup failed for %s/%s: %s', device_id, port, exc)
        return identity

    by_id = {str(row.get('id')): row for row in rows if row.get('id')}
    direct_rows = [
        row for row in rows
        if requested_norm and normalize_interface_name(row.get('interface_name') or '').lower() == requested_norm
    ]
    identity['has_interface_record'] = bool(direct_rows)

    current_vlan_port = None
    current_interface_observation = None
    parsed_vlan_id = _parse_vlan_id(vlan_id)
    if requested_norm and parsed_vlan_id is not None:
        try:
            observation = conn.execute(
                '''SELECT p.vlan_id, p.interface_name, p.port_mode, p.tagging,
                          p.observed_at AS vlan_observed_at,
                          i.interface_name AS observed_interface_name,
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
                   WHERE p.device_id = ?
                     AND p.vlan_id = ?
                     AND LOWER(p.normalized_interface_name) = ?
                     AND (i.device_id IS NULL OR interface_snapshot.successful_generation IS NOT NULL)
                   ORDER BY p.observed_at DESC
                   LIMIT 1''',
                (device_id, parsed_vlan_id, requested_norm),
            ).fetchone()
            if observation:
                current_vlan_port = dict(observation)
                identity['vlan_port_observation'] = {
                    'vlan_id': int(current_vlan_port.get('vlan_id') or 0),
                    'port_mode': str(current_vlan_port.get('port_mode') or 'unknown'),
                    'tagging': str(current_vlan_port.get('tagging') or 'unknown'),
                    'observed_at': current_vlan_port.get('vlan_observed_at'),
                }
                if current_vlan_port.get('observed_interface_type'):
                    current_interface_observation = {
                        'interface_name': current_vlan_port.get('observed_interface_name') or port,
                        'interface_type': current_vlan_port.get('observed_interface_type'),
                        'description': current_vlan_port.get('observed_description') or '',
                        'admin_status': current_vlan_port.get('observed_admin_status') or 'unknown',
                        'oper_status': current_vlan_port.get('observed_oper_status') or 'unknown',
                        'switchport_mode': current_vlan_port.get('port_mode') or 'unknown',
                        'access_vlan': parsed_vlan_id if current_vlan_port.get('port_mode') == 'access' else None,
                        'native_vlan': None,
                        'allowed_vlans': '',
                        '_current_cmdb_snapshot': True,
                    }
                    direct_rows.append(current_interface_observation)
                    identity['has_interface_record'] = True
        except Exception as exc:
            # Older catalogs or incomplete snapshot migrations must fail closed.
            logger.debug(
                '[IPLocator] current VLAN port identity unavailable for %s/%s/%s: %s',
                device_id,
                parsed_vlan_id,
                port,
                exc,
            )

    logical_ids: set[str] = set()
    parent_ids: set[str] = set()
    for row in direct_rows:
        row_id = str(row.get('id') or '')
        if row_id and _trace_interface_is_aggregation(row):
            logical_ids.add(row_id)
        parent_id = str(row.get('parent_interface_id') or '')
        if parent_id:
            parent_ids.add(parent_id)

        # Some older inventories retained channel_group on the member but did
        # not backfill parent_interface_id.  Recover the logical interface by
        # its bundle number when the parent row is present.
        channel_group = str(row.get('channel_group') or '').strip()
        if channel_group and not parent_id:
            for candidate in rows:
                if not _trace_interface_is_aggregation(candidate):
                    continue
                if _trace_aggregation_number(candidate.get('interface_name')) == channel_group:
                    candidate_id = str(candidate.get('id') or '')
                    if candidate_id:
                        parent_ids.add(candidate_id)

    logical_ids.update(parent_ids)
    for logical_id in list(logical_ids):
        parent_row = by_id.get(logical_id)
        if parent_row and _trace_interface_is_aggregation(parent_row):
            identity['is_aggregation'] = True

    member_rows = [
        row for row in rows
        if str(row.get('parent_interface_id') or '') in logical_ids
    ]
    candidate_rows = direct_rows + [
        by_id[parent_id] for parent_id in logical_ids
        if parent_id in by_id and by_id[parent_id] not in direct_rows
    ] + member_rows

    for row in candidate_rows:
        row_id = str(row.get('id') or '')
        if row_id:
            identity['interface_ids'].add(row_id)
        if row_id in logical_ids:
            identity['logical_interface_ids'].add(row_id)
        elif str(row.get('parent_interface_id') or '') in logical_ids:
            identity['member_interface_ids'].add(row_id)

        raw_name = str(row.get('interface_name') or '').strip()
        normalized = normalize_interface_name(raw_name).lower()
        if raw_name:
            identity['port_names'].add(raw_name.lower())
        if normalized:
            identity['port_norms'].add(normalized)
        if _trace_interface_is_aggregation(row):
            identity['is_aggregation'] = True
        if str(row.get('switchport_mode') or '').strip().lower() in {'trunk', 'hybrid', 'tagged'}:
            identity['is_trunk'] = True

    # Only a directly matched physical row can prove that the MAC-table port
    # is a host-facing access port.  Do not infer this from the absence of
    # LLDP/topology: synthetic topology rows and the schema default both use
    # ``access`` without carrying a VLAN fact.
    access_evidence: set[str] = set()
    current_vlan_mode = str((current_vlan_port or {}).get('port_mode') or '').strip().lower()
    current_vlan_tagging = str((current_vlan_port or {}).get('tagging') or '').strip().lower()
    if current_vlan_port:
        if current_vlan_mode == 'access':
            identity['is_trunk'] = False
        elif current_vlan_mode == 'trunk' or current_vlan_tagging == 'tagged':
            identity['is_trunk'] = True
        if current_interface_observation:
            identity['is_physical'] = (
                str(current_interface_observation.get('interface_type') or '').strip().lower()
                in _TRACE_PHYSICAL_TYPES
            )
        elif current_vlan_mode == 'access' and any(
            str(r.get('interface_type') or '').strip().lower() in _TRACE_PHYSICAL_TYPES
            and not _trace_interface_is_aggregation(r)
            for r in direct_rows
        ):
            identity['is_physical'] = True
            identity['is_access'] = True
            access_evidence.add('cmdb_vlan_access')
    for row in direct_rows:
        interface_type = str(row.get('interface_type') or '').strip().lower()
        if interface_type not in _TRACE_PHYSICAL_TYPES or _trace_interface_is_aggregation(row):
            continue
        if (
            current_vlan_port
            and current_interface_observation
            and str(current_interface_observation.get('interface_type') or '').strip().lower()
            not in _TRACE_PHYSICAL_TYPES
        ):
            continue
        if current_vlan_port and current_interface_observation and not row.get('_current_cmdb_snapshot'):
            if current_vlan_mode == 'trunk' or current_vlan_tagging == 'tagged':
                continue
            if current_vlan_mode != 'access' and not (
                _trace_observation_not_older(
                    row.get('last_seen'), current_vlan_port.get('vlan_observed_at'),
                )
                and _trace_observation_not_older(
                    row.get('last_seen'), current_vlan_port.get('interface_observed_at'),
                )
            ):
                continue
        identity['is_physical'] = True
        row_is_current_snapshot = bool(row.get('_current_cmdb_snapshot'))
        if current_vlan_port and not row_is_current_snapshot:
            # A current VLAN snapshot with an explicit trunk/tagged member
            # overrides older shared interface policy. For unknown VLAN mode,
            # only a newer shared interface row may provide access evidence.
            if current_vlan_mode in {'trunk'} or current_vlan_tagging == 'tagged':
                continue
            if current_vlan_mode == 'access':
                access_evidence.add('current_vlan_snapshot:access')
                continue
            if not _trace_observation_not_older(row.get('last_seen'), current_vlan_port.get('vlan_observed_at')):
                continue
        if current_vlan_port and row_is_current_snapshot and current_vlan_mode == 'access':
            access_evidence.add('current_vlan_snapshot:access')
            continue
        access_evidence.update(_trace_access_evidence(row))
    identity['access_evidence'] = sorted(access_evidence)
    identity['is_access'] = bool(identity['is_physical'] and access_evidence)

    # A direct MAC-table bundle name is authoritative enough to prevent a
    # false terminal classification even if interface inventory is incomplete.
    if requested_norm and _TRACE_AGGREGATION_NAME_RE.fullmatch(requested_norm):
        identity['is_aggregation'] = True
    return identity


def _decode_trace_members(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Read aggregation members from the dedicated column or legacy metadata."""
    raw = row.get('members_json')
    if not raw:
        try:
            metadata = _json.loads(row.get('metadata_json') or '{}')
            raw = metadata.get('members') if isinstance(metadata, dict) else None
        except (TypeError, ValueError):
            raw = None
    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except (TypeError, ValueError):
            return []
    return [item for item in (raw or []) if isinstance(item, dict)]


def _find_topology_trace_neighbor(
    conn,
    device_id: str,
    port: str,
    identity: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Find a downstream neighbor using physical, logical, and member evidence."""
    identity = identity or _load_trace_port_identity(conn, device_id, port)
    try:
        rows = [dict(row) for row in conn.execute(
            '''SELECT * FROM topology_links
               WHERE source_device_id = ? OR target_device_id = ?''',
            (device_id, device_id),
        ).fetchall()]
    except Exception as exc:
        logger.debug('[IPLocator] topology trace lookup failed for %s/%s: %s', device_id, port, exc)
        return None

    matches: list[dict[str, Any]] = []
    interface_ids = {str(item) for item in identity.get('interface_ids') or set()}
    port_norms = {str(item).lower() for item in identity.get('port_norms') or set() if item}
    port_names = {str(item).lower() for item in identity.get('port_names') or set() if item}

    for row in rows:
        status = str(row.get('status') or '').strip().lower()
        if status in {'down', 'stale', 'inactive', 'deleted'}:
            continue

        for side, other_side in (('source', 'target'), ('target', 'source')):
            if str(row.get(f'{side}_device_id') or '') != str(device_id):
                continue
            neighbor_id = str(row.get(f'{other_side}_device_id') or '')
            if not neighbor_id or neighbor_id == str(device_id):
                continue

            score = 0
            match_kind = ''
            current_interface_id = str(row.get(f'{side}_interface_id') or '')
            if current_interface_id and current_interface_id in interface_ids:
                score = max(score, 100)
                match_kind = 'interface_id'

            current_raw = str(row.get(f'{side}_port') or '').strip()
            current_normalized = str(row.get(f'{side}_port_normalized') or '').strip().lower()
            for candidate in (current_normalized, normalize_interface_name(current_raw).lower()):
                if candidate and candidate in port_norms:
                    score = max(score, 90)
                    match_kind = match_kind or 'port_normalized'
            aggregation_name = str(row.get(f'{side}_aggregation_name') or '').strip()
            if aggregation_name and (
                aggregation_name.lower() in port_names
                or normalize_interface_name(aggregation_name).lower() in port_norms
            ):
                score = max(score, 90)
                match_kind = match_kind or 'aggregation_name'

            # Logical aggregation links can intentionally leave the
            # normalized endpoint blank.  Their member records still carry
            # the physical interface identities, so match those as well.
            for member in _decode_trace_members(row):
                for endpoint_key in ('source', 'target'):
                    endpoint = member.get(endpoint_key)
                    if not isinstance(endpoint, dict):
                        continue
                    if str(endpoint.get('device_id') or '') != str(device_id):
                        continue
                    member_values = {
                        str(endpoint.get('name') or '').strip().lower(),
                        str(endpoint.get('normalized') or '').strip().lower(),
                    }
                    member_norms = {
                        normalize_interface_name(value).lower()
                        for value in member_values if value
                    }
                    if member_values & port_names or member_norms & port_norms:
                        score = max(score, 85)
                        match_kind = match_kind or 'aggregation_member'

            if score <= 0:
                continue
            matches.append({
                'neighbor_id': neighbor_id,
                'neighbor_name': str(row.get(f'{other_side}_hostname') or '').strip(),
                'neighbor_port': str(
                    row.get(f'{other_side}_port')
                    or row.get(f'{other_side}_port_normalized')
                    or ''
                ).strip(),
                'match_kind': match_kind or 'topology',
                'link_kind': str(row.get('link_kind') or '').strip().lower(),
                'score': score,
                'confidence': float(row.get('confidence') or 0),
                'last_seen': str(row.get('last_seen') or ''),
                'updated_at': str(row.get('updated_at') or ''),
            })

    if not matches:
        return None
    # Stable multi-pass ordering keeps the highest-quality evidence first,
    # then prefers recent observations and finally a stable neighbour id.
    matches.sort(key=lambda item: item['neighbor_id'])
    matches.sort(key=lambda item: (item['last_seen'], item['updated_at']), reverse=True)
    matches.sort(key=lambda item: float(item['confidence']), reverse=True)
    matches.sort(key=lambda item: int(item['score']), reverse=True)
    return matches[0]


def _cached_endpoint_needs_retrace(endpoint: dict[str, Any]) -> bool:
    """Reject unverified cached ports so a historical false terminal is not reused."""
    port = str(endpoint.get('switch_port') or endpoint.get('port') or '').strip()
    normalized = normalize_interface_name(port).lower()
    if not port:
        return True
    if _TRACE_AGGREGATION_NAME_RE.fullmatch(normalized):
        return True

    device_id = endpoint.get('switch_id') or endpoint.get('device_id')
    if not device_id:
        return True
    try:
        conn = get_db_connection()
        try:
            identity = _load_trace_port_identity(conn, str(device_id), port, endpoint.get('vlan'))
        finally:
            conn.close()
        return not _trace_identity_confirms_access_terminal(identity)
    except Exception as exc:
        logger.debug('[IPLocator] cached endpoint validation failed for %s/%s: %s', device_id, port, exc)
        return True


def _check_local_device_ip(device_info: dict, target_ip: str, vrf: str = None) -> dict | None:
    """检查 target_ip 是否是设备的本地接口 IP（如 Loopback 口），支持 VRF 上下文"""
    platform = str(device_info.get('platform') or 'cisco_ios').lower()
    if platform in _ARP_UNSUPPORTED_PLATFORMS:
        return None

    if device_info.get('platform_profile_id'):
        # The current registry action catalog has no VRF-aware local-interface
        # action. Never fall through to a raw CLI command for a bound device;
        # an unparsed result could be attributed to the wrong Profile.
        if vrf:
            return None
        try:
            from services.platform_registry_service import execute_platform_action

            result = execute_platform_action(
                str(device_info['id']),
                'get_ip_interfaces',
                user={
                    'id': f"ip-locator:{device_info.get('id') or 'unknown'}",
                    'username': 'ip-locator',
                    'role': 'Operator',
                    'tenant_id': device_info.get('tenant_id') or '',
                },
            )
            if result.get('success'):
                for record in result.get('records') or []:
                    ip_value = str(record.get('ip_address') or record.get('ip') or '').strip()
                    if target_ip == ip_value or target_ip in ip_value.split('/')[:1]:
                        intf_name = str(record.get('interface') or record.get('local_interface') or '').strip()
                        if intf_name:
                            return {
                                'ip': target_ip,
                                'interface': intf_name,
                                'device_id': device_info.get('id'),
                                'device_name': device_info.get('hostname') or device_info.get('ip_address'),
                            }
                return None
        except Exception as exc:
            logger.debug(f"[IPLocator] Registry local IP query failed on {device_info.get('ip_address')}: {exc}")
            return None
    
    if platform in ('huawei_vrp', 'h3c_comware'):
        cmd = 'display ip interface brief'
    else:
        cmd = 'show ip interface brief'
        
    try:
        output = _send_command(device_info, cmd)
        for line in output.splitlines():
            if re.search(r'\b' + re.escape(target_ip) + r'\b', line):
                parts = line.split()
                if parts:
                    intf_name = parts[0]
                    return {
                        'ip': target_ip,
                        'interface': intf_name,
                        'device_id': device_info.get('id'),
                        'device_name': device_info.get('hostname') or device_info.get('ip_address'),
                    }
    except Exception as exc:
        logger.debug(f"[IPLocator] Local IP check failed on {device_info.get('ip_address')}: {exc}")
    return None


def _get_ip_network_role(target_ip: str) -> dict | None:
    """查询目标 IP 所属的最具体网段（prefix）及其 network_type。

    用于 Smart Trace：互联地址(transit) 背后是网络设备接口，应走路由邻居
    (OSPF/BGP/IS-IS) 与接口状态检查，而非 ARP/MAC 终端定位。
    """
    try:
        ip_obj = ipaddress.ip_address(target_ip)
    except ValueError:
        return None

    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT id, prefix, name, network_type FROM prefixes"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        logger.debug(f"[IPLocator] network role lookup error: {exc}")
        return None

    best = None
    best_len = -1
    for r in rows:
        try:
            net = ipaddress.ip_network(r['prefix'], strict=False)
        except (ValueError, KeyError):
            continue
        if net.version != ip_obj.version:
            continue
        if ip_obj in net and net.prefixlen > best_len:
            best_len = net.prefixlen
            best = r

    if best is None:
        return None
    return {
        'prefix_id': best['id'],
        'prefix': best['prefix'],
        'name': best['name'],
        'network_type': (best['network_type'] or 'server'),
    }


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
    return protocol in {'connected', 'direct', 'local', 'directly connected'} or next_hop in {
        'direct', 'directly connected', 'connected', 'on-link', 'onlink',
    }


def _select_best_route(
    route_rows: list[Any],
    ip_obj: ipaddress._BaseAddress | None,
    *,
    gateway_device_id: str = '',
    access_device_id: str = '',
) -> Any | None:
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
            network = ipaddress.ip_network(str(_row_value(row, 'destination') or ''), strict=False)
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


def _collect_live_interface_status(device_id: str, port: str) -> tuple[str, str]:
    """Read one locator access port without changing the IP-only CMDB snapshot.

    The interface inventory collector intentionally persists only interfaces
    that have an IP address.  An endpoint can still resolve to a physical
    access port, so the locator may need a one-device, read-only status lookup
    when that port has no persisted interface row (or only an ``unknown``
    status).  The existing operational/TextFSM pipeline remains the source of
    truth for vendor parsing; this helper only returns the matching status.
    """
    device_id = str(device_id or '').strip()
    port_key = normalize_interface_name(str(port or '')).lower()
    if not device_id or not port_key:
        return '', ''

    try:
        device = next(
            (item for item in _load_eligible_devices() if str(item.get('id') or '') == device_id),
            None,
        )
        if not device:
            return '', ''

        from services.interface_collection_service import _status_record
        from services.read_only_collection_adapter import collect_read_only_evidence

        payload = collect_read_only_evidence(
            device,
            categories=['interfaces'],
            auth_role='auto',
        )
        category = next(
            (item for item in payload.get('categories') or [] if item.get('key') == 'interfaces'),
            {},
        )
        if not category.get('success') or category.get('parse_status') != 'matched':
            return '', ''

        for record in category.get('records') or []:
            if not isinstance(record, dict):
                continue
            interface_name, _ip, _prefix, admin_status, oper_status = _status_record(record, {})
            if normalize_interface_name(str(interface_name or '')).lower() == port_key:
                return admin_status, oper_status
    except Exception as exc:
        # A live status enrichment failure must not make an otherwise valid
        # IP/MAC/L3 location fail.
        logger.debug(
            "[IPLocator] live interface status lookup failed for %s/%s: %s",
            device_id,
            port,
            exc,
        )

    return '', ''


def _locator_vlan_member_candidates(
    conn,
    *,
    device_id: str,
    vlan_id: Any,
    target_mac: Any,
) -> list[dict[str, Any]]:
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
    try:
        for raw in conn.execute(
            '''SELECT interface_name, description, interface_type, switchport_mode,
                      access_vlan, native_vlan, allowed_vlans, admin_status,
                      oper_status, last_seen
               FROM interfaces WHERE device_id = ?''',
            (device_id,),
        ).fetchall():
            row = dict(raw)
            interface_name = str(row.get('interface_name') or '').strip()
            key = normalize_interface_name(interface_name).lower()
            if not key or is_svi_interface(interface_name) or parse_vlan_id_from_interface(interface_name) == vlan_number:
                continue
            memberships = (
                parse_vlan_values(row.get('access_vlan'))
                | parse_vlan_values(row.get('native_vlan'))
                | parse_vlan_values(row.get('allowed_vlans'))
            )
            if vlan_number in memberships:
                row['source'] = 'interface_inventory'
                row['port_mode'] = str(row.get('switchport_mode') or 'unknown')
                row['tagging'] = 'unknown'
                interface_by_name[key] = row

        current_vlan_ports = conn.execute(
            '''SELECT p.interface_name, p.normalized_interface_name, p.port_mode,
                      p.tagging, p.observed_at,
                      i.interface_type, i.description AS observed_description,
                      i.admin_status AS observed_admin_status,
                      i.oper_status AS observed_oper_status
               FROM cmdb_device_vlan_port_observations p
               JOIN cmdb_collection_snapshots vlan_snapshot
                 ON vlan_snapshot.device_id = p.device_id
                AND vlan_snapshot.domain = 'vlan_inventory'
                AND vlan_snapshot.successful_generation = p.generation
               LEFT JOIN cmdb_device_interface_observations i
                 ON i.device_id = p.device_id
                AND i.normalized_interface_name = p.normalized_interface_name
               LEFT JOIN cmdb_collection_snapshots interface_snapshot
                 ON interface_snapshot.device_id = i.device_id
                AND interface_snapshot.domain = 'interface_inventory'
                AND interface_snapshot.successful_generation = i.generation
               WHERE p.device_id = ? AND p.vlan_id = ?
                 AND (i.device_id IS NULL OR interface_snapshot.successful_generation IS NOT NULL)
               ORDER BY p.observed_at DESC''',
            (device_id, vlan_number),
        ).fetchall()
        for raw in current_vlan_ports:
            row = dict(raw)
            interface_name = str(row.get('interface_name') or '').strip()
            key = str(row.get('normalized_interface_name') or '').strip().lower()
            key = key or normalize_interface_name(interface_name).lower()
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
            for raw in conn.execute(
                '''SELECT mac_address, interface_name, last_updated
                   FROM mac_table WHERE device_id = ? AND vlan_id = ?''',
                (device_id, vlan_number),
            ).fetchall():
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
        latest_mac_row = max(
            matching_mac_rows,
            key=lambda item: str(item.get('last_updated') or ''),
            default=None,
        )
        mac_age = _trace_observation_age_seconds(latest_mac_row.get('last_updated')) if latest_mac_row else None
        mac_is_fresh = bool(
            latest_mac_row
            and mac_age is not None
            and -60 <= mac_age <= ENDPOINT_CACHE_TTL_SECONDS
        )
        identity = _load_trace_port_identity(conn, device_id, interface_name, vlan_number)
        access_confirmed = bool(
            mac_is_fresh
            and _trace_identity_confirms_access_terminal(identity)
        )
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
    candidates.sort(
        key=lambda item: (
            not item['access_confirmed'],
            not item['mac_match'],
            normalize_interface_name(item['interface_name']).lower(),
        )
    )
    return candidates


def _load_locator_topology_links(conn, device_id: str = '') -> list[dict[str, Any]]:
    """Current managed LLDP links for locator uplink/path projection.

    Reads the compatibility ``topology_links`` projection first. When it is
    empty (discovery writes the evidence graph before that projection is
    rebuilt, or the projection is not maintained), falls back to the physical
    evidence graph exactly like ``GET /api/topology/links`` does, so the
    locator and the Topology page agree on which links exist.
    """
    rows = [
        dict(row)
        for row in conn.execute(
            '''SELECT source_device_id, source_hostname, source_port,
                      target_device_id, target_hostname, target_port,
                      status, last_seen
               FROM topology_links
               WHERE COALESCE(status, 'unknown') <> 'stale' '''
        ).fetchall()
    ]
    if rows:
        return rows
    tenant_id = 'tenant-default'
    if device_id:
        try:
            tenant_row = conn.execute(
                "SELECT COALESCE(NULLIF(tenant_id, ''), 'tenant-default') AS tenant_id FROM devices WHERE id = ?",
                (device_id,),
            ).fetchone()
            if tenant_row and tenant_row['tenant_id']:
                tenant_id = str(tenant_row['tenant_id'])
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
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
            for link in get_physical_links(tenant_id=tenant_id, include_stale=False)
            if str(link.get('status') or 'active').lower() != 'stale'
        ]
    except Exception as exc:
        logger.debug("[IPLocator] evidence-graph link fallback unavailable (%s)", type(exc).__name__)
        return []


def _get_ip_locator_context(
    target_ip: str,
    result: dict[str, Any] | None = None,
    *,
    allow_live_interface_status: bool = True,
) -> dict[str, Any]:
    """Aggregate existing IPAM, endpoint, interface and route facts for one IP.

    V2 queued runs pass ``allow_live_interface_status=False`` so this
    supplemental projection cannot issue an unqueued device CLI request.
    Legacy synchronous callers retain the historical read-only enrichment.
    """
    context: dict[str, Any] = {
        'address': {
            'ip': target_ip, 'type': 'unknown', 'prefix': '', 'prefix_length': None,
            'netmask': '', 'network_type': '', 'purpose': '', 'status': '', 'last_seen': '',
        },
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
        'freshness': {
            'endpoint_last_seen': '', 'arp_last_updated': '', 'mac_last_updated': '',
            'interface_last_seen': '', 'collected_at': _beijing_now_iso(),
        },
        'path': [],
    }

    def set_if_empty(target: dict[str, Any], key: str, value: Any) -> None:
        if target.get(key) in (None, '', 'unknown') and value not in (None, ''):
            target[key] = value

    try:
        ip_obj = ipaddress.ip_address(target_ip)
    except ValueError:
        ip_obj = None

    try:
        conn = get_db_connection()
        try:
            prefix_rows = conn.execute(
                '''SELECT p.id, p.prefix, p.name, p.network_type, p.gateway, p.vlan_id,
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
            ).fetchall()

            best_prefix = None
            best_prefix_len = -1
            if ip_obj:
                for row in prefix_rows:
                    try:
                        network = ipaddress.ip_network(row['prefix'], strict=False)
                    except (ValueError, TypeError, KeyError):
                        continue
                    if network.version == ip_obj.version and ip_obj in network and network.prefixlen > best_prefix_len:
                        best_prefix = row
                        best_prefix_len = network.prefixlen

            if best_prefix:
                network = ipaddress.ip_network(best_prefix['prefix'], strict=False)
                context['address'].update({
                    'type': best_prefix['network_type'] or 'server',
                    'prefix': best_prefix['prefix'] or '',
                    'prefix_length': network.prefixlen,
                    'netmask': str(network.netmask),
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
                    context['l2'].update({
                        'vlan': str(best_prefix['vlan_number']),
                        'vlan_name': best_prefix['vlan_name'] or '',
                        'vlan_source': 'ipam_prefix',
                    })
                elif best_prefix['vlan_id']:
                    prefix_vlan = _parse_vlan_id(best_prefix['vlan_id'])
                    if prefix_vlan:
                        context['l2'].update({
                            'vlan': str(prefix_vlan),
                            'vlan_source': 'ipam_prefix_id',
                        })

            ip_row = conn.execute(
                '''SELECT ip.address, ip.hostname, ip.mac_address, ip.device_id,
                          ip.interface_name, ip.device_type, ip.status, ip.description,
                          ip.last_seen
                   FROM ip_addresses ip
                   WHERE ip.address = ? OR ip.ip_address = ?
                   ORDER BY CASE WHEN ip.address = ? THEN 0 ELSE 1 END LIMIT 1''',
                (target_ip, target_ip, target_ip),
            ).fetchone()
            if ip_row:
                context['address']['status'] = ip_row['status'] or ''
                context['address']['last_seen'] = ip_row['last_seen'] or ''
                set_if_empty(context['address'], 'type', ip_row['device_type'])
                set_if_empty(context['business'], 'hostname', ip_row['hostname'])
                set_if_empty(context['business'], 'description', ip_row['description'])
                set_if_empty(context['l2'], 'mac', ip_row['mac_address'])

            endpoint = conn.execute(
                '''SELECT ne.ip, ne.mac, ne.hostname, ne.asset_type, ne.switch_id,
                          ne.switch_port, ne.vlan, ne.vrf, ne.site, ne.source_type,
                           ne.last_seen, d.hostname AS switch_name, d.owner_team,
                           d.criticality, d.site_id AS device_site_id,
                           COALESCE(s.site_name, s.site_code, d.site) AS device_site
                   FROM network_endpoints ne
                   LEFT JOIN devices d ON d.id = ne.switch_id
                   LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))
                   WHERE ne.ip = ? AND ne.is_active = 1
                   ORDER BY ne.last_seen DESC LIMIT 1''',
                (target_ip,),
            ).fetchone()
            endpoint_needs_retrace = False
            endpoint_identity: dict[str, Any] = {}
            if endpoint:
                endpoint_port = str(endpoint['switch_port'] or '').strip()
                endpoint_normalized = normalize_interface_name(endpoint_port).lower()
                if _TRACE_AGGREGATION_NAME_RE.fullmatch(endpoint_normalized):
                    endpoint_needs_retrace = True
                elif endpoint['switch_id'] and endpoint_port:
                    endpoint_identity = _load_trace_port_identity(
                        conn,
                        str(endpoint['switch_id']),
                        endpoint_port,
                        endpoint.get('vlan'),
                    )
                    # The context view may retain a physical endpoint as a
                    # historical L2 hint when VLAN discovery has not populated
                    # the access VLAN yet.  It must still reject logical,
                    # Trunk, and known non-physical endpoints.  The locate
                    # result itself uses the stricter terminal predicate and
                    # will never fast-path an unverified endpoint cache.
                    endpoint_needs_retrace = bool(
                        endpoint_identity.get('is_aggregation')
                        or endpoint_identity.get('is_trunk')
                        or (
                            endpoint_identity.get('has_interface_record')
                            and not endpoint_identity.get('is_physical')
                        )
                    )

            location = None
            trace_port_candidate = None
            if result:
                result_locations = result.get('locations') or []
                location = next((
                    item for item in result_locations
                    if not item.get('is_uplink')
                    and str(item.get('type') or '') in {
                        'PATH_TRACED', 'PATH_TRACED_PARTIAL', 'SNMP_ENDPOINT',
                    }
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
            elif (
                endpoint
                and not endpoint_needs_retrace
                and not (result and result.get('trace_status') == 'incomplete')
            ):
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

            arp_row = conn.execute(
                '''SELECT a.mac_address, a.vlan_id, a.interface_name, a.last_updated,
                          d.hostname AS device_name, a.device_id
                   FROM arp_table a
                   LEFT JOIN devices d ON d.id = a.device_id
                   WHERE a.ip_address = ?
                   ORDER BY a.last_updated DESC LIMIT 1''',
                (target_ip,),
            ).fetchone()
            if arp_row:
                arp_interface_vlan = parse_vlan_id_from_interface(arp_row['interface_name'])
                arp_vlan = str(arp_row['vlan_id'] or arp_interface_vlan or '')
                set_if_empty(l2, 'mac', arp_row['mac_address'])
                if arp_vlan:
                    if not l2['vlan']:
                        l2['vlan'] = arp_vlan
                    if str(l2.get('vlan') or '') == arp_vlan and str(
                        l2.get('vlan_source') or ''
                    ).strip().lower() in {'', 'unknown', 'arp'}:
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
                    candidate_key = normalize_interface_name(
                        str(candidate.get('interface_name') or '')
                    ).lower()
                    if candidate_key in candidate_by_port:
                        existing = candidate_by_port[candidate_key]
                        existing.update(candidate)
                        continue
                    l2['vlan_member_candidates'].append(candidate)
                    candidate_by_port[candidate_key] = candidate

                confirmed_candidates = [
                    item for item in l2['vlan_member_candidates']
                    if item.get('access_confirmed')
                ]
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
                    context['freshness']['mac_last_updated'] = (
                        confirmed_port.get('mac_match_last_updated') or ''
                    )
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
                        context['freshness']['mac_last_updated'] = (
                            mac_mapped_port.get('mac_match_last_updated') or ''
                        )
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
                matching_interfaces = [
                    row for row in interface_rows
                    if normalize_interface_name(str(row['interface_name'] or '')).lower() == port_key
                ]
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
                    try:
                        obs_row = conn.execute(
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
                        ).fetchone()
                        if obs_row:
                            if not str(l2.get('description') or '').strip() and str(obs_row['description'] or '').strip():
                                l2['description'] = str(obs_row['description']).strip()
                            for status_field in ('admin_status', 'oper_status'):
                                current_val = str(l2.get(status_field) or '').strip().lower()
                                obs_val = str(obs_row[status_field] or '').strip()
                                if current_val in {'', 'unknown', '-', '--'} and obs_val.lower() not in {'', 'unknown', '-', '--'}:
                                    l2[status_field] = obs_val
                    except Exception:
                        pass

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
                telemetry = next(
                    (
                        row for row in telemetry_rows
                        if normalize_interface_name(str(row['interface_name'] or '')).lower() == port_key
                    ),
                    None,
                )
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
                if allow_live_interface_status and (
                    _interface_status_is_unknown(l2.get('admin_status'))
                    or _interface_status_is_unknown(l2.get('oper_status'))
                ):
                    live_admin, live_oper = _collect_live_interface_status(switch_id, port)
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
                vlan_row = conn.execute(
                    '''SELECT name FROM vlans
                       WHERE vlan_id = ? AND (? = '' OR COALESCE(site_id, '') = ?)
                       ORDER BY CASE WHEN COALESCE(site_id, '') = ? THEN 0 ELSE 1 END
                       LIMIT 1''',
                     (vlan_number, resolved_site_id, resolved_site_id, resolved_site_id),
                ).fetchone()
                if vlan_row:
                    l2['vlan_name'] = vlan_row['name'] or ''
                binding_rows = conn.execute(
                    '''SELECT business_system, department, owner, business_level
                       FROM vlan_business_bindings
                       WHERE vlan_id = ?
                         AND (site_id = ? OR (site_id = '' AND ? = ''))
                         AND status <> 'retired'
                       ORDER BY business_system''',
                     (vlan_number, resolved_site_id, resolved_site_id),
                ).fetchall()
                if binding_rows:
                    context['business']['business_systems'] = [row['business_system'] for row in binding_rows]
                    context['business']['department'] = context['business']['department'] or binding_rows[0]['department'] or ''
                    context['business']['owner'] = context['business']['owner'] or binding_rows[0]['owner'] or ''
                    context['business']['business_level'] = next(
                        (level for level in ('P1', 'P2', 'P3', 'P4') if any(row['business_level'] == level for row in binding_rows)),
                        '',
                    )

            asset = conn.execute(
                '''SELECT asset_type, hostname, department, status, notes, site_id
                   FROM physical_assets
                   WHERE business_ip = ? OR management_ip = ?
                   ORDER BY CASE WHEN business_ip = ? THEN 0 ELSE 1 END LIMIT 1''',
                (target_ip, target_ip, target_ip),
            ).fetchone()
            if asset:
                set_if_empty(context['business'], 'hostname', asset['hostname'])
                set_if_empty(context['business'], 'asset_type', asset['asset_type'])
                set_if_empty(context['business'], 'department', asset['department'])
                set_if_empty(context['business'], 'site', asset['site_id'])
                set_if_empty(context['business'], 'description', asset['notes'])
                if not context['address']['status']:
                    context['address']['status'] = asset['status'] or ''

            device_ids = {str(v) for v in (
                l2.get('switch_id'), best_prefix['gateway_device_id'] if best_prefix else ''
            ) if v}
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
                    {
                        'id': row['id'], 'severity': row['severity'], 'title': row['title'],
                        'created_at': row['created_at'], 'interface': row['interface_name'] or '',
                    }
                    for row in alert_rows
                ]

            route_rows = conn.execute(
                '''SELECT rt.device_id, rt.destination, rt.next_hop, rt.protocol, rt.outgoing_interface,
                          rt.vrf_name, rt.last_updated, d.hostname AS device_name
                   FROM route_table rt
                   LEFT JOIN devices d ON d.id = rt.device_id
                   WHERE COALESCE(rt.active, 1) = 1
                   ORDER BY rt.last_updated DESC LIMIT 1000'''
            ).fetchall()
            # Prefer live trace direct-gateway evidence (connected L3 hop /
            # gateway_candidates) over stale or upstream BGP entries in route_table.
            # ``result`` is optional: context-only callers (and the LLDP
            # uplink projection below) run without a live locate result.
            trace_result = result if isinstance(result, dict) else {}
            arp_source = trace_result.get('arp_source')
            trace_gateways = [
                item for item in (trace_result.get('gateway_candidates') or [])
                if isinstance(item, dict)
            ]
            trace_l3_paths = [
                item for item in (trace_result.get('l3_paths') or [])
                if isinstance(item, dict)
            ]
            connected_hop = next(
                (
                    hop for hop in trace_l3_paths
                    if str(hop.get('protocol') or '').strip().lower() in {'connected', 'direct', 'local'}
                ),
                None,
            )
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
                    try:
                        gw_ip_candidates = list(conn.execute(
                            '''SELECT interface_name, ip_address, ip_prefix_length
                               FROM interfaces
                               WHERE device_id = ?
                                 AND ip_address IS NOT NULL AND ip_address != '' ''',
                            (gw_dev_id,),
                        ).fetchall())
                        try:
                            gw_ip_candidates.extend(conn.execute(
                                '''SELECT i.interface_name, i.ip_address, i.ip_prefix_length
                                   FROM cmdb_device_interface_observations i
                                   JOIN cmdb_collection_snapshots s
                                     ON s.device_id = i.device_id
                                    AND s.domain = 'interface_inventory'
                                    AND s.successful_generation = i.generation
                                   WHERE i.device_id = ?
                                     AND i.ip_address IS NOT NULL AND i.ip_address != '' ''',
                                (gw_dev_id,),
                            ).fetchall())
                        except Exception:
                            pass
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
                            if cand_plen is not None:
                                try:
                                    cand_net = ipaddress.ip_network(f'{cand_ip}/{int(cand_plen)}', strict=False)
                                    if cand_net.version == ip_obj.version and ip_obj in cand_net:
                                        matched_gw_ip = cand_ip
                                except (ValueError, TypeError):
                                    pass
                        if matched_gw_ip:
                            context['l3']['gateway'] = matched_gw_ip
                    except Exception:
                        pass

            best_route = _select_best_route(
                route_rows,
                ip_obj,
                gateway_device_id=str(
                    (best_prefix['gateway_device_id'] if best_prefix else '')
                    or context['l3'].get('gateway_device_id')
                    or ''
                ),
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
                path.extend([
                    {'kind': 'ip', 'label': target_ip, 'detail': context['address']['type'] or 'IP'},
                    {'kind': 'mac', 'label': l2['mac'], 'detail': 'ARP'},
                ])
            if l2.get('switch_name') or l2.get('switch_id'):
                path.append({
                    'kind': 'access',
                    'label': l2.get('switch_name') or l2.get('switch_id'),
                    'detail': l2.get('port') or '',
                })
            if l2.get('vlan'):
                path.append({
                    'kind': 'vlan',
                    'label': f"VLAN {l2['vlan']}",
                    'detail': l2.get('vlan_name') or l2.get('vlan_source') or '',
                })

            access_id = str(l2.get('switch_id') or '')
            # Interface-generated Prefixes usually have no configured
            # gateway_device_id; fall back to the gateway device resolved from
            # live trace / connected-route evidence above.
            gateway_id = (
                (str(best_prefix['gateway_device_id'] or '') if best_prefix else '')
                or str(context['l3'].get('gateway_device_id') or '')
            )
            if access_id and gateway_id and access_id == gateway_id:
                # A directly routed subnet can have its gateway SVI on the
                # same switch as the endpoint. In that case there is no
                # access-to-gateway BFS to run, but the switch can still have
                # an LLDP uplink to a distribution/core neighbor.
                link_rows = _load_locator_topology_links(conn, access_id)
                upstream_candidates: list[tuple[str, str, str, str]] = []
                seen_candidates: set[tuple[str, str, str, str]] = set()
                endpoint_port_key = normalize_interface_name(str(l2.get('port') or '')).lower()
                for link in link_rows:
                    source_id = str(link['source_device_id'] or '')
                    target_id = str(link['target_device_id'] or '')
                    if source_id == access_id:
                        candidate = (
                            target_id,
                            link['target_hostname'] or target_id,
                            link['source_port'] or '',
                            link['target_port'] or '',
                        )
                    elif target_id == access_id:
                        candidate = (
                            source_id,
                            link['source_hostname'] or source_id,
                            link['target_port'] or '',
                            link['source_port'] or '',
                        )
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
                        {
                            'device': neighbor_name or neighbor_id,
                            'device_id': neighbor_id,
                            'port': local_port or '',
                            'peer_port': neighbor_port or '',
                        }
                        for neighbor_id, neighbor_name, local_port, neighbor_port in upstream_candidates
                    ]
                path.append({
                    'kind': 'gateway',
                    'label': context['l3']['gateway_device'] or gateway_id,
                    'detail': context['l3']['gateway_interface'] or '',
                })
            elif access_id and gateway_id and access_id != gateway_id:
                link_rows = _load_locator_topology_links(conn, access_id)
                adjacency: dict[str, list[tuple[str, str, str, str]]] = {}
                for link in link_rows:
                    source_id = str(link['source_device_id'] or '')
                    target_id = str(link['target_device_id'] or '')
                    if not source_id or not target_id:
                        continue
                    adjacency.setdefault(source_id, []).append((
                        target_id, link['target_hostname'] or target_id,
                        link['source_port'] or '', link['target_port'] or '',
                    ))
                    adjacency.setdefault(target_id, []).append((
                        source_id, link['source_hostname'] or source_id,
                        link['target_port'] or '', link['source_port'] or '',
                    ))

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
                        {
                            'device': device_name or device_id,
                            'device_id': device_id,
                            'port': local_port or '',
                            'peer_port': neighbor_port or '',
                        }
                        for device_id, device_name, local_port, neighbor_port in device_hops
                    ]
                    path_device_ids = {item[0] for item in device_hops}
                    # LLDP gives adjacency, not traffic direction.  A device
                    # that is not on the selected access-to-gateway path is
                    # therefore a peer/other neighbor, not a downstream device.
                    context['l3']['adjacent_devices'] = [
                        {
                            'device': neighbor_name or neighbor_id,
                            'device_id': neighbor_id,
                            'port': local_port or '',
                            'peer_port': neighbor_port or '',
                        }
                        for neighbor_id, neighbor_name, local_port, neighbor_port in adjacency.get(access_id, [])
                        if neighbor_id not in path_device_ids
                    ]
                    for index, (device_id, device_name, local_port, neighbor_port) in enumerate(device_hops):
                        is_gateway = device_id == gateway_id
                        path.append({
                            'kind': 'gateway' if is_gateway else 'transit',
                            'label': device_name or device_id,
                            'detail': (
                                f"{local_port} ↔ {neighbor_port}" if local_port or neighbor_port else ''
                            ),
                        })
            if context['address']['prefix']:
                path.append({
                    'kind': 'network',
                    'label': context['address']['prefix'],
                    'detail': context['address']['purpose'] or context['address']['network_type'] or '',
                })
            context['path'] = path
        finally:
            conn.close()
    except Exception as exc:
        logger.debug(f"[IPLocator] context aggregation error for {target_ip}: {exc}")

    return context


def _initial_mac_lookup_status() -> dict[str, Any]:
    """Return the status used before an ARP MAC has been resolved."""
    return {
        'status': 'not_attempted',
        'device_id': '',
        'device': '',
        'command': '',
        'record_count': 0,
        'port': '',
        'vlan': '',
        'reason': '尚未获得 ARP MAC，未执行 MAC 表查询',
        'error_code': 'MAC_QUERY_NOT_ATTEMPTED',
    }


def _update_mac_lookup_status(
    result: dict[str, Any],
    lookup_status: dict[str, Any] | None,
) -> None:
    """Attach one MAC query attempt while preserving an earlier match.

    A path trace can query more than one switch.  If an upstream switch
    matched the MAC but a downstream switch did not, the aggregate result must
    not regress from ``found`` to ``not_found``; the attempt history retains
    the downstream reason for diagnostics.
    """
    if not isinstance(lookup_status, dict):
        return
    status = str(lookup_status.get('status') or '').strip().lower()
    if status not in _MAC_LOOKUP_STATUSES:
        return

    attempts = result.setdefault('mac_lookup_attempts', [])
    attempts.append(dict(lookup_status))
    current = result.get('mac_lookup') or _initial_mac_lookup_status()
    current_status = str(current.get('status') or '').strip().lower()
    if current_status != 'found' or status == 'found':
        result['mac_lookup'] = dict(lookup_status)
    else:
        aggregate = dict(current)
        aggregate['last_status'] = status
        aggregate['last_device_id'] = lookup_status.get('device_id') or ''
        aggregate['last_device'] = lookup_status.get('device') or ''
        aggregate['last_reason'] = lookup_status.get('reason') or ''
        aggregate['last_error_code'] = lookup_status.get('error_code') or ''
        result['mac_lookup'] = aggregate
    result['mac_lookup']['attempt_count'] = len(attempts)


def _mac_lookup_fallback_note(status: str) -> str:
    """Build a user-facing ARP fallback note from a structured status."""
    return {
        'disabled': '该设备未开启 MAC 表查询，当前定位基于 ARP 记录',
        'unsupported': '该设备不支持 MAC 表查询，当前定位基于 ARP 记录',
        'query_failed': 'MAC 表查询失败，当前定位基于 ARP 记录',
        'not_found': '已查询 MAC 表但未找到该 MAC，当前定位基于 ARP 记录',
    }.get(status, 'MAC 表未提供可用结果，当前定位基于 ARP 记录')


def locate_ip(target_ip: str, force_refresh: bool = False) -> dict[str, Any]:
    """
    核心定位逻辑：IP → MAC（ARP） → Port（MAC表 + LLDP 拓扑追踪）

    性能与精度策略：
    - L1 级事实库缓存：优先查询 network_endpoints 表，0 连接数据库毫秒返回。
    - L2 级 IP 资产库：查询 ip_inventory（Loopback/VIP等无 ARP 设备 IP）与 IPAM / 设备管理 IP。
    - L3 级 拓扑跳步追踪（Path-Tracing）：缓存未命中时，使用数据库 links 拓扑库寻找邻居交换机，消除实时的 show lldp neighbors 命令行连接。
    - ARP 记录中的接口仅作为来源证据；最终转发端口必须来自该设备的 MAC 表，避免把 SVI/LAG 直接当成主机端口。
    """
    result: dict[str, Any] = {
        'target_ip': target_ip,
        'found': False,
        'mac': None,
        'mac_display': None,
        'arp_source': None,
        'locations': [],
        'searched_devices': {'arp': [], 'mac': [], 'lldp': []},
        'cache': {
            'enabled': True,
            'arp_cache_hit': False,
            'ttl_seconds': ARP_CACHE_TTL_SECONDS,
            'force_refresh': force_refresh,
            'cached_at': None,
        },
        'timestamp': _beijing_now_iso(),
        'errors': [],
        'trace_status': 'not_started',
        'trace_hops': [],
        'mac_lookup': _initial_mac_lookup_status(),
        'mac_lookup_attempts': [],
    }
    # Return the IPAM/L2/L3/business facts even when live ARP lookup is unavailable.
    result['context'] = _get_ip_locator_context(target_ip)

    # ── Step -1: 网段角色识别 ──
    # 互联地址 (Transit) 背后是网络设备接口，应切换到路由/邻居检查策略，
    # 而非 ARP/MAC 终端定位。Loopback 同理标注以供前端区分展示。
    net_role = _get_ip_network_role(target_ip)
    if net_role:
        result['address_role'] = net_role['network_type']
        result['prefix_info'] = {
            'prefix': net_role['prefix'],
            'name': net_role['name'],
        }

    if net_role and net_role['network_type'] == 'transit':
        result['found'] = True
        result['is_transit'] = True
        result['recommended_checks'] = [
            'routing_table', 'ospf', 'bgp', 'interface_status',
        ]
        loc = {
            'switch_id': None,
            'switch_name': '',
            'port': '',
            'vlan': '',
            'type': 'TRANSIT_LINK',
            'is_uplink': True,
            'note': (
                '设备互联地址 (Transit Network)：该地址背后为网络设备接口，'
                '建议进行路由邻居 (OSPF/BGP/IS-IS) 与接口状态检查，'
                '而非 ARP/MAC 终端定位。'
            ),
        }
        # 尝试补充该互联地址归属的设备与接口
        try:
            conn = get_db_connection()
            try:
                row = conn.execute(
                    "SELECT inv.device_id, inv.interface, d.hostname "
                    "FROM ip_inventory inv "
                    "LEFT JOIN devices d ON inv.device_id = d.id "
                    "WHERE inv.ip = ?",
                    (target_ip,),
                ).fetchone()
                if row:
                    loc['switch_id'] = row['device_id']
                    loc['switch_name'] = row['hostname'] or ''
                    loc['port'] = row['interface'] or ''
                    loc['note'] += (
                        f" 归属设备: {row['hostname'] or row['device_id']}，"
                        f"接口: {row['interface'] or 'N/A'}。"
                    )
            finally:
                conn.close()
        except Exception as exc:
            logger.debug(f"[IPLocator] transit device lookup error: {exc}")
        result['locations'] = [loc]
        result['trace_status'] = 'transit'
        return result

    # ── Step 0: 预检查缓存与 IP 资产库 ──
    if not force_refresh:
        # 1. 查找 network_endpoints 事实缓存
        cached_ep = _get_cached_endpoint(target_ip)
        cached_age = _age_seconds(cached_ep.get('last_seen')) if cached_ep else None
        cached_endpoint_needs_retrace = (
            _cached_endpoint_needs_retrace(cached_ep) if cached_ep else False
        )
        if (
            cached_ep
            and not cached_endpoint_needs_retrace
            and cached_age is not None
            and cached_age <= ENDPOINT_CACHE_TTL_SECONDS
        ):
            result['found'] = True
            result['mac'] = cached_ep['mac']
            result['mac_display'] = _format_mac(cached_ep['mac'])
            result['locations'] = [{
                'switch_id': cached_ep.get('switch_id') or cached_ep.get('device_id'),
                'switch_name': cached_ep.get('site') or '',
                'port': cached_ep.get('switch_port') or cached_ep.get('port'),
                'vlan': cached_ep.get('vlan') or '',
                'type': 'CACHED_ENDPOINT',
                'is_uplink': False,
                'note': '本地事实缓存命中',
            }]
            result['cache']['cached_at'] = cached_ep.get('last_seen')
            result['cache']['arp_cache_hit'] = True
            result['trace_status'] = 'cached'
            return result
        if cached_endpoint_needs_retrace:
            result['cache']['endpoint_cache_invalidated'] = True
            result['cache']['endpoint_cache_reason'] = (
                '历史缓存端口未通过已确认的物理 Access 接入口校验，必须重新执行 MAC + 拓扑追踪'
            )
        elif cached_ep:
            result['cache']['endpoint_cache_stale'] = True
            result['cache']['endpoint_cache_age_seconds'] = cached_age

        # 2. 查找 ip_inventory 资产库 (支持 Loopback/设备接口等无 ARP 数据)
        try:
            conn = get_db_connection()
            try:
                row = conn.execute(
                    "SELECT inv.ip, inv.mask, inv.device_id, inv.interface, inv.type, d.hostname "
                    "FROM ip_inventory inv "
                    "LEFT JOIN devices d ON inv.device_id = d.id "
                    "WHERE inv.ip = ?",
                    (target_ip,)
                ).fetchone()
                if row:
                    result['found'] = True
                    result['mac'] = 'N/A'
                    result['mac_display'] = 'N/A (IP 资产登记)'
                    result['locations'] = [{
                        'switch_id': row['device_id'],
                        'switch_name': row['hostname'] or '',
                        'port': row['interface'],
                        'vlan': '',
                        'type': 'IP_INVENTORY',
                        'is_uplink': False,
                        'note': f"该 IP 为网络设备登记资产，接口: {row['interface']}, 类型: {row['type']}",
                    }]
                    result['trace_status'] = 'inventory'
                    return result
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"[IPLocator] ip_inventory check error: {e}")

    # ── 一次性加载可通过 SNMP 或 SSH 采集的在线设备 ──
    all_eligible = _load_eligible_devices(allow_snmp_only=True)
    if not all_eligible:
        result['errors'].append('没有可用的设备用于查询')
        return result

    # A user-triggered lookup uses the same role/SVI capability rules as the
    # background ARP sweep. The ordinary collection plan keeps ARP opt-in,
    # so filtering only through ``filter_devices`` would incorrectly produce
    # an empty list for otherwise valid L3 gateways.
    gateway_devices = _load_realtime_arp_devices(all_eligible)

    target_mac: str = ''
    arp_source_info: dict | None = None

    # ── Step 1: ARP 懒加载缓存（仅按 IP 命中，不做全网预采集） ──
    if not force_refresh:
        cached_arp = _get_cached_arp(target_ip)
        if cached_arp:
            preferred_gateway_id = (
                ((result.get('context') or {}).get('l3') or {}).get('gateway_device_id')
            )
            cached_source = dict(cached_arp.get('arp_source') or {}) or None
            cached_source_id = str((cached_source or {}).get('device_id') or '')
            if preferred_gateway_id and cached_source_id and cached_source_id != str(preferred_gateway_id):
                result['cache']['arp_cache_gateway_mismatch'] = True
                result['cache']['arp_cache_expected_gateway'] = str(preferred_gateway_id)
            else:
                target_mac = str(cached_arp.get('mac') or '')
                arp_source_info = cached_source
                if arp_source_info is not None and cached_arp.get('vlan'):
                    arp_source_info.setdefault('vlan', cached_arp['vlan'])
                result['cache']['arp_cache_hit'] = True
                result['cache']['cached_at'] = cached_arp.get('cached_at')

    # ── Step 1.5: 未命中缓存则并发 ARP 实时查询 ──
    # Do not let the first SSH future to finish decide the ARP source.  A
    # prefix-bound gateway is authoritative, while completion order is not.
    if not target_mac:
        if gateway_devices:
            workers = _calc_ssh_workers(len(gateway_devices))
            arp_hits: list[tuple[dict[str, Any], dict[str, Any]]] = []
            with ThreadPoolExecutor(max_workers=workers) as executor:
                future_map: dict[Future, dict] = {}
                for dev in gateway_devices:
                    f = executor.submit(
                        _targeted_arp_query,
                        dev,
                        target_ip,
                        None,
                        force_refresh,
                    )
                    future_map[f] = dev

                for future in as_completed(future_map):
                    dev = future_map[future]
                    dev_label = dev.get('hostname') or dev.get('ip_address')
                    result['searched_devices']['arp'].append(dev_label)

                    try:
                        arp_hit = future.result()
                    except Exception as exc:
                        logger.debug(f"[IPLocator] ARP future error for {dev_label}: {exc}")
                        continue

                    if arp_hit:
                        arp_hits.append((dev, arp_hit))

            preferred_gateway_id = (
                ((result.get('context') or {}).get('l3') or {}).get('gateway_device_id')
            )
            selected_arp_hit = _select_realtime_arp_hit(arp_hits, preferred_gateway_id)
            if selected_arp_hit:
                _selected_device, arp_hit = selected_arp_hit
                target_mac = arp_hit['mac']
                arp_source_info = {
                    'device_id': arp_hit['source_device_id'],
                    'device': arp_hit['source_device'],
                    'interface': arp_hit['interface'],
                    'vlan': arp_hit.get('vlan', ''),
                }

        if target_mac:
            _set_cached_arp(target_ip, target_mac, arp_source_info)

    # ── Step 1.7: 如果 ARP 未找到，并发检查是否是网络设备自身的本地接口/环回口 ──
    if not target_mac:
        workers = _calc_ssh_workers(len(all_eligible))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map_local = {
                executor.submit(_check_local_device_ip, dev, target_ip): dev
                for dev in all_eligible
            }
            for future in as_completed(future_map_local):
                dev = future_map_local[future]
                try:
                    local_hit = future.result()
                    if local_hit:
                        target_mac = 'N/A'
                        result['mac'] = 'N/A'
                        result['mac_display'] = 'N/A (环回口/设备接口)'
                        result['arp_source'] = {
                            'device_id': local_hit['device_id'],
                            'device': local_hit['device_name'],
                            'interface': local_hit['interface']
                        }
                        result['found'] = True
                        result['locations'] = [{
                            'switch_id': local_hit['device_id'],
                            'switch_name': local_hit['device_name'],
                            'port': local_hit['interface'],
                            'vlan': '',
                            'type': 'DEVICE_INTERFACE',
                            'is_uplink': False,
                            'note': '该 IP 为网络设备自身的接口/环回口地址',
                        }]
                        result['trace_status'] = 'local_interface'
                        for pending_f in future_map_local:
                            if not pending_f.done():
                                pending_f.cancel()
                        return result
                except Exception as exc:
                    logger.debug(f"[IPLocator] Local IP check error: {exc}")

    if not target_mac:
        result['errors'].append(f'在 {len(gateway_devices)} 台网关设备的 ARP 表中未找到 {target_ip}')
        return result

    result['mac'] = target_mac
    result['mac_display'] = _format_mac(target_mac)
    result['arp_source'] = arp_source_info

    # ── Step 2: 拓扑追踪定位 (Path Tracing) ──
    arp_source_info = arp_source_info or {}
    curr_device_id = arp_source_info.get('device_id')
    visited_switches = {curr_device_id} if curr_device_id else set()
    trace_notes = []
    trace_hops: list[dict[str, Any]] = []
    terminal_switch_id = None
    terminal_port = None
    terminal_vlan = ''
    terminal_vlan_source = 'unknown'
    terminal_type = 'DYNAMIC'
    trace_incomplete = False
    trace_error = ''
    source_port_identity: dict[str, Any] | None = None

    trace_notes.append(
        f"开始追踪：源 ARP 学习自网关 {arp_source_info.get('device')} "
        f"({arp_source_info.get('interface')})"
    )
    if not curr_device_id:
        trace_incomplete = True
        trace_error = 'ARP 记录缺少来源设备，无法开始 MAC 表和拓扑追踪。'

    try:
        conn = get_db_connection()
        try:
            while curr_device_id and len(trace_hops) < 64:
                dev_dict = next((d for d in all_eligible if d.get('id') == curr_device_id), None)
                if not dev_dict:
                    trace_notes.append(f"设备 ID {curr_device_id} 不在管理资产中或未在线，追踪终止。")
                    trace_incomplete = True
                    trace_error = '拓扑追踪到的下游设备不在当前可管理资产中，无法确认终端接入口。'
                    terminal_switch_id = None
                    terminal_port = None
                    break

                dev_label = dev_dict.get('hostname') or dev_dict.get('ip_address')
                result['searched_devices']['mac'].append(dev_label)

                try:
                    mac_query_result = _targeted_mac_query(
                        dev_dict,
                        target_mac,
                        force_refresh=force_refresh,
                    )
                    mac_records = list(mac_query_result or [])
                    lookup_status = getattr(mac_query_result, 'status', None)
                    if not isinstance(lookup_status, dict):
                        lookup_status = _mac_lookup_status(
                            dev_dict,
                            'found' if mac_records else 'not_found',
                            reason=(
                                'MAC 表已命中目标地址'
                                if mac_records
                                else '已查询 MAC 表，但未找到目标地址'
                            ),
                            error_code='' if mac_records else 'MAC_NOT_FOUND',
                            record_count=len(mac_records),
                            port=str((mac_records[0] if mac_records else {}).get('port') or ''),
                            vlan=str((mac_records[0] if mac_records else {}).get('vlan') or ''),
                        )
                    _update_mac_lookup_status(result, lookup_status)
                except Exception as e:
                    trace_notes.append(f"查询设备 {dev_label} MAC 表出错: {e}")
                    _update_mac_lookup_status(
                        result,
                        _mac_lookup_status(
                            dev_dict,
                            'query_failed',
                            reason='MAC 表查询执行失败',
                            error_code='MAC_QUERY_FAILED',
                        ),
                    )
                    trace_incomplete = True
                    trace_error = f'设备 {dev_label} 的 MAC 表查询失败，无法确认终端接入口。'
                    terminal_switch_id = None
                    terminal_port = None
                    break

                if not mac_records:
                    trace_notes.append(f"在设备 {dev_label} 上未匹配到 MAC {target_mac}。")
                    if trace_hops:
                        trace_incomplete = True
                        trace_error = f'已追踪到上联设备 {dev_label}，但下游 MAC 表未找到目标 MAC，链路未完成。'
                        terminal_switch_id = None
                        terminal_port = None
                    else:
                        # ARP may legitimately be learned on a router or on
                        # a device whose bridge table is unavailable.  It is
                        # still safe to expose this as ARP-only unless the
                        # source interface itself is a bundle/trunk.
                        source_port_identity = _load_trace_port_identity(
                            conn, curr_device_id, arp_source_info.get('interface') or '',
                            arp_source_info.get('vlan'),
                        )
                        if source_port_identity.get('is_aggregation') or source_port_identity.get('is_trunk'):
                            trace_incomplete = True
                            trace_error = (
                                f'设备 {dev_label} 的 ARP 来源接口 '
                                f"{arp_source_info.get('interface') or 'N/A'} 是聚合/Trunk 接口，"
                                '但没有足够的 MAC/拓扑证据确认终端端口。'
                            )
                            trace_hops.append({
                                'switch_id': curr_device_id,
                                'switch_name': dev_label,
                                'port': arp_source_info.get('interface') or '',
                                'vlan': arp_source_info.get('vlan') or '',
                                'vlan_source': 'arp',
                                'type': 'ARP_SOURCE',
                                'is_uplink': True,
                                'is_aggregation': bool(source_port_identity.get('is_aggregation')),
                                'is_trunk': bool(source_port_identity.get('is_trunk')),
                            })
                    break

                mac_rec = mac_records[0]
                curr_port = str(mac_rec.get('port') or '').strip()
                if not curr_port:
                    trace_incomplete = True
                    trace_error = f'设备 {dev_label} 的 MAC 表记录缺少端口，无法确认终端接入口。'
                    trace_notes.append(f'设备 {dev_label} 命中目标 MAC，但 MAC 表记录没有端口字段。')
                    terminal_switch_id = None
                    terminal_port = None
                    trace_hops.append({
                        'switch_id': curr_device_id,
                        'switch_name': dev_label,
                        'port': '',
                        'vlan': str(mac_rec.get('vlan') or ''),
                        'vlan_source': mac_rec.get('vlan_source') or 'mac_table',
                        'type': 'MAC_TABLE_NO_PORT',
                        'is_uplink': True,
                    })
                    break
                terminal_vlan = mac_rec.get('vlan', '')
                terminal_vlan_source = mac_rec.get('vlan_source', 'mac_table') if terminal_vlan else 'unknown'
                terminal_type = mac_rec.get('type', 'DYNAMIC')

                port_identity = _load_trace_port_identity(
                    conn, curr_device_id, curr_port, terminal_vlan,
                )
                current_hop = {
                    'switch_id': curr_device_id,
                    'switch_name': dev_label,
                    'port': curr_port,
                    'vlan': terminal_vlan,
                    'vlan_source': terminal_vlan_source,
                    'type': terminal_type,
                    'is_uplink': False,
                    'has_interface_record': bool(port_identity.get('has_interface_record')),
                    'is_physical': bool(port_identity.get('is_physical')),
                    'is_access': bool(port_identity.get('is_access')),
                    'access_evidence': port_identity.get('access_evidence') or [],
                    'is_aggregation': bool(port_identity.get('is_aggregation')),
                    'is_trunk': bool(port_identity.get('is_trunk')),
                }
                trace_hops.append(current_hop)

                terminal_switch_id = curr_device_id
                terminal_port = curr_port

                # 判断是否为上联端口
                neighbor = _find_topology_trace_neighbor(
                    conn, curr_device_id, curr_port, port_identity
                )
                if neighbor:
                    neighbor_id = neighbor['neighbor_id']
                    neighbor_name = neighbor.get('neighbor_name') or neighbor_id
                    current_hop.update({
                        'is_uplink': True,
                        'neighbor_id': neighbor_id,
                        'neighbor_name': neighbor_name,
                        'neighbor_port': neighbor.get('neighbor_port') or '',
                        'evidence': neighbor.get('match_kind') or 'topology',
                    })
                    trace_notes.append(
                        f"[拓扑缓存命中/{neighbor.get('match_kind') or 'topology'}] "
                        f"接口 {curr_port} 连接了下游邻居 {neighbor_name}"
                    )
                    if neighbor_id in visited_switches:
                        trace_incomplete = True
                        trace_error = f'拓扑在设备 {dev_label} 的接口 {curr_port} 形成环路，无法确认终端接入口。'
                        terminal_switch_id = None
                        terminal_port = None
                        break
                    if not any(d.get('id') == neighbor_id for d in all_eligible):
                        trace_incomplete = True
                        trace_error = f'下游设备 {neighbor_name} 不在当前可管理资产中，无法继续追踪。'
                        terminal_switch_id = None
                        terminal_port = None
                        break
                    curr_device_id = neighbor_id
                    visited_switches.add(curr_device_id)
                    terminal_switch_id = None
                    terminal_port = None
                    continue

                result['searched_devices']['lldp'].append(dev_label)
                try:
                    lldp_records = _collect_lldp_from_device(dev_dict)
                except Exception as e:
                    logger.debug(f"[IPLocator] Error querying LLDP neighbors on {dev_label}: {e}")
                    lldp_records = []

                lldp_match = next(
                    (
                        lrec for lrec in lldp_records
                        if normalize_interface_name(lrec.get('local_interface') or '').lower()
                        in port_identity.get('port_norms', set())
                    ),
                    None,
                )
                if lldp_match and lldp_match.get('neighbor'):
                    neighbor_name = lldp_match['neighbor']
                    neighbor_dev = lookup_neighbor_device(conn, neighbor_name, "")
                    current_hop.update({
                        'is_uplink': True,
                        'neighbor_name': neighbor_name,
                        'neighbor_port': lldp_match.get('neighbor_port') or '',
                        'evidence': 'lldp',
                    })
                    if neighbor_dev and neighbor_dev['id'] not in visited_switches:
                        curr_device_id = neighbor_dev['id']
                        visited_switches.add(curr_device_id)
                        terminal_switch_id = None
                        terminal_port = None
                        trace_notes.append(
                            f"设备 {dev_label} 接口 {curr_port} 连接了下游邻居 "
                            f"{neighbor_name}，继续追踪。"
                        )
                        continue

                    trace_incomplete = True
                    trace_error = (
                        f"发现接口 {curr_port} 存在邻居 {neighbor_name}，"
                        '但邻居不在管理资产中或已访问过，无法确认终端接入口。'
                    )
                    terminal_switch_id = None
                    terminal_port = None
                    trace_notes.append(
                        f"发现接口 {curr_port} 存在邻居 {neighbor_name}，"
                        '但其不在管理资产中或已访问过，追踪终止。'
                    )
                    break

                if port_identity.get('is_aggregation') or port_identity.get('is_trunk'):
                    trace_incomplete = True
                    trace_error = (
                        f"设备 {dev_label} 接口 {curr_port} 是聚合/Trunk 接口，"
                        '未找到对应的下挂拓扑或 LLDP 邻居，不能判定为主机接入口。'
                    )
                    current_hop['is_uplink'] = True
                    terminal_switch_id = None
                    terminal_port = None
                    trace_notes.append(
                        f"设备 {dev_label} 接口 {curr_port} 是聚合/Trunk 接口但未找到下挂邻居，"
                        '追踪未完成，不能判定为直连主机。'
                    )
                    break

                if not _trace_identity_confirms_access_terminal(port_identity):
                    trace_incomplete = True
                    if not port_identity.get('is_physical'):
                        trace_error = (
                            f'设备 {dev_label} 接口 {curr_port} 没有已确认的普通物理接口记录，'
                            '不能判定为主机接入口。'
                        )
                    else:
                        trace_error = (
                            f'设备 {dev_label} 接口 {curr_port} 无下挂拓扑/LLDP 邻居，'
                            '但没有明确的 Access/Edge/Untagged 或 Access VLAN 证据，'
                            '不能仅凭“无邻居”判定为主机接入口。'
                        )
                    terminal_switch_id = None
                    terminal_port = None
                    trace_notes.append(
                        f"设备 {dev_label} 接口 {curr_port} 无下挂邻居，但接口缺少明确的主机接入口证据，"
                        '追踪未完成。'
                    )
                    break

                trace_notes.append(
                    f"设备 {dev_label} 接口 {curr_port} 无下挂邻居，且接口具有明确的 Access/Edge/Untagged 或 Access VLAN 证据，"
                    '判定为直连主机的接入端口。'
                )
                break

            if len(trace_hops) >= 64 and not terminal_switch_id:
                trace_incomplete = True
                trace_error = '拓扑追踪超过最大跳数，无法确认终端接入口。'
        finally:
            conn.close()
    except Exception as exc:
        logger.error(f"[IPLocator] Path tracing database error: {exc}")
        trace_incomplete = True
        trace_error = '拓扑追踪读取数据库失败，无法确认终端接入口。'
        terminal_switch_id = None
        terminal_port = None

    # ── Step 3: 构造最终结果与缓存 ──
    result['trace_hops'] = trace_hops
    if trace_incomplete:
        result['trace_status'] = 'incomplete'
        result['found'] = False
        if trace_error and trace_error not in result['errors']:
            result['errors'].append(trace_error)
        last_hop = trace_hops[-1] if trace_hops else None
        if last_hop:
            result['locations'] = [{
                'switch_id': last_hop.get('switch_id'),
                'switch_name': last_hop.get('switch_name') or '',
                'port': last_hop.get('port') or '',
                'vlan': last_hop.get('vlan') or '',
                'vlan_source': last_hop.get('vlan_source') or 'unknown',
                'type': 'TRACE_INCOMPLETE',
                'is_uplink': True,
                'note': ' -> '.join(trace_notes),
            }]
    elif terminal_switch_id and terminal_port:
        result['trace_status'] = 'terminal'
        term_dev = next((d for d in all_eligible if d.get('id') == terminal_switch_id), None)
        term_label = term_dev.get('hostname') or term_dev.get('ip_address') if term_dev else ''
        
        result['found'] = True
        result['locations'] = [{
            'switch_id': terminal_switch_id,
            'switch_name': term_label,
            'port': terminal_port,
            'vlan': terminal_vlan,
            'vlan_source': terminal_vlan_source,
            'type': 'PATH_TRACED',
            'is_uplink': False,
            'note': ' -> '.join(trace_notes),
        }]
        
        # 保存事实缓存
        _set_cached_endpoint(
            ip=target_ip,
            mac=target_mac,
            device_id=terminal_switch_id,
            port=terminal_port,
            vlan=terminal_vlan,
            site=term_label,
            confidence='98% (精准拓扑追踪端口)',
            source_type='path_traced'
        )
    elif arp_source_info:
        result['trace_status'] = 'arp_only'
        result['found'] = True
        mac_lookup_status = str(
            (result.get('mac_lookup') or {}).get('status') or 'not_found'
        ).strip().lower()
        result['locations'] = [{
            'switch_id': arp_source_info.get('device_id'),
            'switch_name': arp_source_info.get('device'),
            'port': arp_source_info.get('interface') or 'N/A',
            'vlan': arp_source_info.get('vlan', ''),
            'vlan_source': arp_source_info.get('vlan_source', 'arp_vid') if arp_source_info.get('vlan') else 'unknown',
            'type': 'ARP_DIRECT',
            'is_uplink': False,
            'note': _mac_lookup_fallback_note(mac_lookup_status),
        }]
    
    result['context'] = _get_ip_locator_context(target_ip, result)
    return result



async def locate_ip_async(target_ip: str) -> dict[str, Any]:
    """异步包装，在线程池中执行阻塞的 SSH 操作。"""
    return await asyncio.to_thread(locate_ip, target_ip)


async def locate_ip_async_with_options(target_ip: str, force_refresh: bool = False) -> dict[str, Any]:
    """异步包装（带选项），支持强制刷新跳过缓存。"""
    return await asyncio.to_thread(locate_ip, target_ip, force_refresh)


# ── 后台全量 ARP 采集 ──────────────────────────────────────────────

def _load_arp_collection_state() -> dict[str, dict[str, Any]]:
    """Load retry state once so a sweep does not query the DB per device."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT device_id, consecutive_failures, next_retry_at,
                   circuit_state, failure_class
            FROM device_collection_status
            WHERE collector = 'arp'
            """
        ).fetchall()
        return {str(row['device_id']): dict(row) for row in rows}
    except Exception as exc:
        logger.warning("[ARP Sweep] Could not load retry state: %s", exc)
        return {}
    finally:
        conn.close()


def _load_mac_collection_state() -> dict[str, dict[str, Any]]:
    """Load FDB retry state once per scheduled sweep."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """SELECT device_id, consecutive_failures, next_retry_at,
                      circuit_state, failure_class
                 FROM device_collection_status
                WHERE collector = 'mac_table'"""
        ).fetchall()
        return {str(row['device_id']): dict(row) for row in rows}
    except Exception as exc:
        logger.warning("[FDB Sweep] Could not load retry state: %s", exc)
        return {}
    finally:
        conn.close()


def _load_svi_evidence() -> set[str]:
    """Return device ids whose interface inventory proves a vendor SVI."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT device_id, interface_name, ip_address, primary_ip, is_l3 FROM interfaces"
        ).fetchall()
    except Exception:
        try:
            rows = conn.execute(
                "SELECT device_id, interface_name, ip_address FROM interfaces"
            ).fetchall()
        except Exception as exc:
            logger.debug("[ARP Sweep] Could not load SVI evidence: %s", exc)
            return set()
    finally:
        conn.close()

    evidence: set[str] = set()
    for row in rows:
        row_data = dict(row) if hasattr(row, 'keys') else row
        name = str(row_data['interface_name'] or '').strip()
        ip_value = str(row_data.get('ip_address') or row_data.get('primary_ip') or '').strip()
        if is_svi_interface(name) and ip_value not in {'', '--', 'unassigned', '0.0.0.0'}:
            evidence.add(str(row_data['device_id']))
    return evidence


def _load_route_l3_evidence() -> set[str]:
    """Return device ids whose interface inventory proves L3 capability."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT device_id, interface_name, ip_address, primary_ip, is_l3 FROM interfaces"
        ).fetchall()
    except Exception as exc:
        logger.debug("[Route Collector] Could not load interface L3 evidence: %s", exc)
        return set()
    finally:
        conn.close()

    evidence: set[str] = set()
    for row in rows:
        row_data = dict(row) if hasattr(row, 'keys') else row
        device_id = str(row_data.get('device_id') or '').strip()
        interface_name = str(row_data.get('interface_name') or '').strip()
        ip_value = str(row_data.get('ip_address') or row_data.get('primary_ip') or '').strip()
        raw_is_l3 = row_data.get('is_l3')
        is_l3 = raw_is_l3 is True or str(raw_is_l3 or '').strip().lower() in {'1', 'true', 'yes', 'on'}
        has_usable_ip = ip_value.lower() not in {'', '--', 'unassigned', '0.0.0.0'}
        if device_id and has_usable_ip and (is_l3 or is_svi_interface(interface_name)):
            evidence.add(device_id)
    return evidence


def _select_route_devices(
    all_eligible: list[dict],
    *,
    respect_collection_policy: bool = True,
) -> tuple[list[dict], dict[str, int]]:
    """Select route-capable devices, enforcing the resolved plan when requested."""
    l3_evidence = _load_route_l3_evidence()
    stats = {
        'credentialed_online': len(all_eligible),
        'selected': 0,
        'role': 0,
        'explicit': 0,
        'interface_evidence': 0,
        'policy_disabled': 0,
        'policy_ignored': 0,
        'no_l3_evidence': 0,
    }
    selected: list[dict] = []
    for device in all_eligible:
        explicit = explicit_collector_override(device, 'routes')
        role = normalize_device_role(device.get('role'))
        device_id = str(device.get('id') or '').strip()
        if respect_collection_policy:
            if not should_collect(device, 'routes'):
                stats['policy_disabled'] += 1
                continue
            if explicit is True:
                stats['explicit'] += 1
            elif role in _ROUTE_L3_ROLES:
                stats['role'] += 1
            elif device_id in l3_evidence:
                stats['interface_evidence'] += 1
            else:
                # A named collection template may explicitly enable RIB for a
                # device whose inventory role is not one of the legacy L3 keys.
                stats['explicit'] += 1
        else:
            if explicit is not None:
                stats['policy_ignored'] += 1
            if role in _ROUTE_L3_ROLES:
                stats['role'] += 1
            elif device_id in l3_evidence:
                stats['interface_evidence'] += 1
            else:
                stats['no_l3_evidence'] += 1
                continue
        selected.append(device)

    selected.sort(key=lambda item: str(item.get('id') or item.get('ip_address') or ''))
    stats['selected'] = len(selected)
    return selected, stats


def _arp_device_is_due(state: dict[str, Any], now: datetime) -> bool:
    retry_at = state.get('next_retry_at')
    if not retry_at:
        return True
    try:
        parsed = datetime.fromisoformat(str(retry_at).replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed <= now
    except (TypeError, ValueError):
        return True


def _prepare_arp_candidate(
    device: dict,
    svi_devices: set[str],
    *,
    respect_collection_policy: bool = False,
) -> dict | None:
    """Apply the shared ARP capability rules to one eligible device.

    The collection-plan defaults intentionally keep SSH-heavy collectors
    opt-in.  IP Locator is an explicit, user-triggered lookup, so L3 devices
    and devices with a discovered SVI/VLANIF are valid ARP candidates unless
    the operator explicitly disabled ARP for that device.
    """
    role = normalize_device_role(device.get('role'))
    explicit = explicit_collector_override(device, 'arp')
    if explicit is False:
        return None

    if respect_collection_policy:
        if not should_collect(device, 'arp'):
            return None
        candidate = dict(device)
        if explicit is None:
            candidate['_arp_policy_override'] = True
        return candidate

    capable_by_role = role in _ARP_L3_ROLES
    capable_by_svi = (
        str(device.get('id') or '') in svi_devices
        and role in _ARP_SVI_ROLES
    )
    if explicit is not True and not (capable_by_role or capable_by_svi):
        return None

    if explicit is None and (capable_by_role or capable_by_svi):
        candidate = dict(device)
        candidate['_arp_policy_override'] = True
        return candidate
    return device


def _load_realtime_arp_devices(all_eligible: list[dict]) -> list[dict]:
    """Select all ARP-capable devices for an on-demand IP lookup.

    Unlike the bounded background sweep, a user-triggered lookup must be able
    to query every eligible ARP source and must not reserve or consume the
    sweep cursor.
    """
    svi_devices = _load_svi_evidence()
    candidates = [
        candidate
        for device in all_eligible
        if (candidate := _prepare_arp_candidate(device, svi_devices)) is not None
    ]
    candidates.sort(key=lambda item: str(item.get('id') or item.get('ip_address') or ''))
    return candidates


_ARP_SOURCE_ROLE_PRIORITY = {
    'gateway': 0,
    'core': 1,
    'router': 2,
    'firewall': 3,
    'distribution': 4,
    'dist': 4,
    'aggregation': 5,
    'l3switch': 6,
    'switch': 7,
    'access': 8,
}


def _select_realtime_arp_hit(
    hits: list[tuple[dict[str, Any], dict[str, Any]]],
    preferred_gateway_id: Any = '',
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Select an ARP source deterministically, honoring the IPAM gateway.

    Concurrent SSH completion order is not a routing decision.  If the
    matched prefix names a gateway device, that device wins; otherwise the
    role and stable device id provide a repeatable fallback.
    """
    if not hits:
        return None
    preferred = str(preferred_gateway_id or '')
    return min(
        hits,
        key=lambda item: (
            0 if preferred and str(item[0].get('id') or '') == preferred else 1,
            _ARP_SOURCE_ROLE_PRIORITY.get(normalize_device_role(item[0].get('role')), 99),
            str(item[0].get('id') or item[0].get('ip_address') or ''),
        ),
    )


def _load_prefix_gateway_device_ids() -> set[str]:
    """Return device IDs explicitly designated as IPAM Prefix L3 gateways."""
    try:
        conn = get_db_connection()
    except Exception:
        return set()
    try:
        rows = conn.execute(
            """SELECT DISTINCT gateway_device_id
                 FROM prefixes
                WHERE COALESCE(gateway_device_id, '') <> ''
                  AND COALESCE(status, 'active') <> 'stale'"""
        ).fetchall()
        return {str(row['gateway_device_id']).strip() for row in rows if row['gateway_device_id']}
    except Exception:
        return set()
    finally:
        conn.close()


_TERMINAL_EXCLUDED_NETWORK_TYPES = frozenset({'loopback', 'transit', 'p2p', 'wan'})
_LOOPBACK_IF_RE = re.compile(r'^(?:loopback\s?\d*|loop\d+|lo\d*)(?:\.\d+)?$', re.IGNORECASE)
_SVI_IF_RE = re.compile(r'^(?:vlan[-_ ]?(?:interface|if)?\s?\d+|vlanif\d+|vl\d+|svi\d*|bdif\d+|irb\.\d+)$', re.IGNORECASE)


def _terminal_gateway_auto_enabled() -> bool:
    import os
    return str(os.getenv('ARP_AUTO_TERMINAL_GATEWAYS', '1')).strip().lower() not in {'0', 'false', 'no', 'off'}


def _load_terminal_gateway_device_ids() -> dict[str, str]:
    """Derive one ARP source device per registered *endpoint* Prefix.

    An endpoint Prefix is a registered, non-stale Prefix that can hold hosts:
    IPv4 /28 or larger (IPv6 /124 or larger) and not typed loopback/transit/
    p2p/wan. Its ARP source is, in order: the device whose interface address
    equals the Prefix gateway IP, else the SVI owner with the lowest address,
    else the routed-interface owner with the lowest address. Loopback
    interfaces never qualify. Point-to-point and loopback Prefixes are left to
    interface-state evidence instead of ARP.

    Returns {device_id: prefix_cidr} for logging. Disabled with
    ARP_AUTO_TERMINAL_GATEWAYS=0.
    """
    if not _terminal_gateway_auto_enabled():
        return {}
    import ipaddress as _ip
    try:
        conn = get_db_connection()
    except Exception:
        return {}
    try:
        rows = conn.execute(
            """SELECT p.id AS prefix_id, p.prefix, COALESCE(p.network_type, '') AS network_type,
                      COALESCE(p.gateway, '') AS gateway,
                      ip.address, COALESCE(NULLIF(ip.device_id, ''), i.device_id) AS device_id,
                      COALESCE(NULLIF(i.interface_name, ''), ip.interface_name, '') AS interface_name
                 FROM ip_addresses ip
                 LEFT JOIN interfaces i
                   ON i.id = ip.interface_id
                  AND (COALESCE(ip.device_id, '') = '' OR i.device_id = ip.device_id)
                 JOIN prefixes p ON p.id = ip.subnet_id
                WHERE COALESCE(NULLIF(ip.device_id, ''), NULLIF(i.device_id, ''), '') <> ''
                  AND COALESCE(ip.status, 'active') NOT IN ('released', 'available', 'deprecated')
                  AND COALESCE(p.status, 'active') NOT IN ('stale', 'deprecated', 'container')"""
        ).fetchall()
        from services.ipam_service import _current_cmdb_interface_ip_observations

        current_interface_observations = _current_cmdb_interface_ip_observations(conn)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return {}
    finally:
        conn.close()

    actual_interface_ips: set[tuple[str, str, str]] = set()
    for observation in current_interface_observations:
        device_id = str(observation.get('device_id') or '').strip()
        interface_name = str(
            observation.get('normalized_interface_name')
            or observation.get('interface_name')
            or ''
        ).strip()
        if not device_id or not interface_name:
            continue
        try:
            observed_ip = str(_ip.ip_address(str(observation.get('ip_address') or '').split('/')[0].strip()))
        except ValueError:
            continue
        actual_interface_ips.add((device_id, normalize_interface_name(interface_name).lower(), observed_ip))

    by_prefix: dict[str, dict] = {}
    for row in rows:
        try:
            network = _ip.ip_network(str(row['prefix'] or ''), strict=False)
            address = _ip.ip_address(str(row['address'] or '').split('/')[0].strip())
        except ValueError:
            continue
        if address not in network:
            continue
        # A formal binding is not enough to add a device to automatic ARP
        # collection. Corroborate the same address on that device/interface in
        # the latest successful interface_inventory generation. A stable
        # interface_id supplies the actual name when legacy IPAM data omitted it.
        device_id = str(row['device_id'] or '').strip()
        interface_name = str(row['interface_name'] or '').strip()
        interface_key = normalize_interface_name(interface_name).lower()
        if not interface_key or (device_id, interface_key, str(address)) not in actual_interface_ips:
            continue
        max_len = 28 if network.version == 4 else 124
        if network.prefixlen > max_len:
            continue
        if str(row['network_type'] or '').strip().lower() in _TERMINAL_EXCLUDED_NETWORK_TYPES:
            continue
        interface_name = str(row['interface_name'] or '').strip()
        if _LOOPBACK_IF_RE.match(interface_name):
            continue
        gateway = str(row['gateway'] or '').split('/')[0].strip()
        is_gateway = bool(gateway) and gateway == str(address)
        rank = (0 if is_gateway else 1, 0 if _SVI_IF_RE.match(interface_name) else 1, int(address))
        entry = by_prefix.get(str(row['prefix_id']))
        if entry is None or rank < entry['rank']:
            by_prefix[str(row['prefix_id'])] = {
                'rank': rank, 'device_id': str(row['device_id']), 'prefix': str(network),
            }
    selected: dict[str, str] = {}
    for entry in by_prefix.values():
        selected.setdefault(entry['device_id'], entry['prefix'])
    return selected


def _select_arp_scope_devices() -> list[dict]:
    """Side-effect-free ARP scope: edge switches/APs, L3 Prefix gateways,
    endpoint-segment gateway owners and explicit opt-ins (no backoff/cursor)."""
    all_eligible = _load_eligible_devices(
        allow_snmp_only=True,
        include_snmp_unconfigured=True,
        include_snmp_table_platforms=True,
    )
    gateway_device_ids = _load_prefix_gateway_device_ids()
    terminal_gateway_ids = _load_terminal_gateway_device_ids()
    edge_roles = {'access', 'access-layer-switch', '接入交换机', 'ap', 'wireless-ap', '无线ap', '无线接入点'}
    terminal_devices = []
    auto_selected: list[str] = []
    for device in all_eligible:
        override = explicit_collector_override(device, 'arp')
        if override is False:
            continue
        role_value = device.get('physical_asset_device_role') or device.get('role')
        role = normalize_device_role(role_value)
        dev_id = str(device.get('id') or '').strip()
        if override is True or role in edge_roles or (dev_id and dev_id in gateway_device_ids):
            terminal_devices.append(device)
        elif dev_id and dev_id in terminal_gateway_ids:
            # Owner of an endpoint Prefix's gateway/SVI: its ARP table is the
            # authoritative host list for that segment. Role is not consulted.
            terminal_devices.append(device)
            auto_selected.append(
                f"{device.get('hostname') or dev_id}({terminal_gateway_ids[dev_id]})"
            )
    if auto_selected:
        logger.debug(
            "[ARP Sweep] Endpoint-prefix gateway devices added by interface ownership: %s",
            ", ".join(sorted(auto_selected)),
        )
    return terminal_devices


def _arp_collection_scope_device_ids() -> set[str] | None:
    """Device IDs currently inside the ARP collection scope; None if unknown."""
    try:
        return {str(d.get('id') or '').strip() for d in _select_arp_scope_devices() if d.get('id')}
    except Exception as exc:  # pragma: no cover - defensive, display-only
        logger.debug("[ARP Table] scope resolution failed: %s", exc)
        return None


def _load_arp_sweep_devices(
    run_id: str = '',
    device_ids: set[str] | None = None,
) -> tuple[list[dict], int, int]:
    """Select edge switches/APs, configured L3 Prefix gateways, and explicit ARP opt-ins."""
    all_eligible = _select_arp_scope_devices()
    if device_ids is not None:
        all_eligible = [device for device in all_eligible if str(device.get('id') or '') in device_ids]
    state_by_device = _load_arp_collection_state()
    now = datetime.now(timezone.utc)
    candidates: list[dict] = []
    skipped_backoff = 0

    for device in all_eligible:
        # Explicit per-device opt-out remains authoritative.
        if explicit_collector_override(device, 'arp') is False:
            continue
        candidate = dict(device)
        candidate['_arp_policy_override'] = True
        state = state_by_device.get(str(candidate.get('id') or ''), {})
        if not _arp_device_is_due(state, now):
            skipped_backoff += 1
            continue
        candidates.append(candidate)

    candidates.sort(key=lambda item: str(item.get('id') or item.get('ip_address') or ''))
    if not candidates:
        return [], len(all_eligible), skipped_backoff

    batch = reserve_collector_sweep_batch(
        'arp',
        total_candidates=len(candidates),
        batch_size=ARP_MAX_DEVICES_PER_SWEEP,
        run_id=run_id,
    )
    start = int(batch.get('start_cursor') or 0) % len(candidates)
    selected_count = min(len(candidates), int(batch.get('selected_count') or len(candidates)))
    selected = [candidates[(start + offset) % len(candidates)] for offset in range(selected_count)]
    return selected, len(all_eligible), skipped_backoff


def _classify_arp_failure(error: Any) -> str:
    text = str(error or '').lower()
    if 'table returned no rows' in text:
        return 'no_data'
    if any(token in text for token in ('not configured', 'not enabled', 'not supported', 'unsupported', 'no usable')):
        return 'unsupported'
    if 'authentication' in text or 'auth' in text or 'permission' in text:
        return 'auth_failed'
    if 'no command' in text or 'not supported' in text or 'unsupported' in text:
        return 'unsupported'
    if 'limit' in text or 'concurrency' in text or 'rate' in text:
        return 'rate_limited'
    if any(token in text for token in ('timeout', 'timed out', 'unreachable', 'refused', 'closed', 'network')):
        return 'unreachable'
    return 'collection_failed'


def _arp_retry_delay(failure_class: str, failure_count: int) -> int:
    if failure_class == 'no_data':
        # The normal job interval controls empty-table polling. Adding a full
        # interval from completion could skip the next scheduled tick.
        return 0
    if failure_class == 'unsupported':
        return _ARP_UNSUPPORTED_RETRY_SECONDS
    if failure_class == 'auth_failed':
        return _ARP_AUTH_RETRY_SECONDS
    if failure_class == 'rate_limited':
        return 60
    exponent = max(0, min(6, failure_count - 1))
    return min(_ARP_RETRY_MAX_SECONDS, _ARP_RETRY_BASE_SECONDS * (2 ** exponent))


def _load_scheduled_snmp_arp_contexts(
    device_id: str,
    *,
    is_v3: bool | None,
    profile_context_name: str = "",
) -> list[dict[str, Any]]:
    """Return one polling spec per exact active SNMP routing-context key."""
    if is_v3 is False:
        conn = get_db_connection()
        try:
            contexts = [dict(row) for row in conn.execute(
                """SELECT context_source, context_type, local_context_key, local_context_name
                     FROM ipam_device_routing_contexts
                    WHERE device_id = ? AND status = 'active'
                    ORDER BY context_source, local_context_key, context_type""",
                (device_id,),
            ).fetchall()]
        finally:
            conn.close()

        # SNMPv2c has no contextName selector. When no VRF or unresolved
        # context is configured, its ordinary ARP table is Global. Resolve it
        # automatically only if the tenant has one active Global address space
        # (the projection below enforces that uniqueness); configured VRFs
        # remain unresolved instead of being mistaken for Global.
        if any(str(row.get("context_type") or "").strip().lower() in {"vrf", "unknown"} for row in contexts):
            return [{
                "context_source": "snmp", "context_type": "unknown",
                "local_context_key": "", "local_context_name": "",
                "request_context_name": "",
            }]
        if len(contexts) == 1 and str(contexts[0].get("context_type") or "").strip().lower() == "global":
            mapping = contexts[0]
            return [{
                "context_source": "snmp", "context_type": "global",
                "local_context_key": str(mapping.get("local_context_key") or "global"),
                "local_context_name": str(mapping.get("local_context_name") or "Global / default"),
                "request_context_name": "",
            }]
        if not contexts:
            return [{
                "context_source": "snmp", "context_type": "global",
                "local_context_key": "global", "local_context_name": "Global / default",
                "request_context_name": "",
            }]
        return [{
            "context_source": "snmp", "context_type": "unknown",
            "local_context_key": "", "local_context_name": "",
            "request_context_name": "",
        }]

    conn = get_db_connection()
    try:
        rows = conn.execute(
            """SELECT context_type, local_context_key, local_context_name
                 FROM ipam_device_routing_contexts
                WHERE device_id = ? AND context_source = 'snmp'
                  AND status = 'active'
                ORDER BY local_context_key, context_type""",
            (device_id,),
        ).fetchall()
    finally:
        conn.close()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row["local_context_key"] or "").strip()
        grouped.setdefault(key, []).append(dict(row))

    contexts: list[dict[str, Any]] = []
    for key, candidates in sorted(grouped.items()):
        if len(candidates) == 1:
            mapping = candidates[0]
            context_type = str(mapping.get("context_type") or "unknown").strip().lower()
            local_context_name = str(mapping.get("local_context_name") or "").strip()
        else:
            # One SNMP contextName cannot safely feed multiple address spaces.
            # Collect it once and retain the raw key as unresolved evidence.
            context_type = "unknown"
            local_context_name = ""
        contexts.append({
            "context_source": "snmp",
            "context_type": context_type,
            "local_context_key": key,
            "local_context_name": local_context_name,
            "request_context_name": key,
        })

    configured_context = str(profile_context_name or "").strip()
    if configured_context and configured_context not in grouped:
        contexts.append({
            "context_source": "snmp",
            "context_type": "unknown",
            "local_context_key": configured_context,
            "local_context_name": "",
            "request_context_name": configured_context,
        })
    if not contexts:
        contexts.append({
            "context_source": "snmp",
            "context_type": "unknown",
            "local_context_key": configured_context,
            "local_context_name": "",
            "request_context_name": configured_context,
        })
    return contexts


def _raw_arp_local_context(record: dict[str, Any], fallback: dict[str, Any]) -> tuple[str, str]:
    """Retain parser-reported context keys when no trusted mapping stamps a type."""
    raw_key = _record_value(
        record,
        "local_context_key", "vrf_id", "vrf_name", "vrf", "vpn_instance",
        "routing_instance", "routing_context", "virtual_router", "address_space",
        "vrf_context",
    )
    if isinstance(raw_key, dict):
        raw_key = (
            raw_key.get("local_context_key") or raw_key.get("vrf_id")
            or raw_key.get("vrf_name") or raw_key.get("vrf_context")
        )
    key = str(raw_key or "").strip()
    if not key:
        key = str(fallback.get("local_context_key") or "").strip()
    raw_name = _record_value(
        record, "local_context_name", "routing_context_name", "vrf_name", "vpn_instance_name",
    )
    name = str(raw_name or fallback.get("local_context_name") or "").strip()
    return key, name


def _begin_scheduled_snmp_arp_context(
    *,
    device_id: str,
    context: dict[str, Any],
    attempted_at: str,
    run_id: str,
) -> int:
    from services.ipam_current_endpoint_observation_service import begin_current_endpoint_collection

    conn = get_db_connection()
    try:
        generation = begin_current_endpoint_collection(
            conn,
            device_id=device_id,
            context_source=str(context["context_source"]),
            context_type=str(context["context_type"]),
            local_context_key=str(context["local_context_key"]),
            attempted_at=attempted_at,
            run_id=run_id,
        )
        conn.commit()
        return generation
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_scheduled_snmp_arp_context(
    *,
    device_id: str,
    context: dict[str, Any],
    generation: int,
    status: str,
    attempted_at: str,
    completed_at: str,
    run_id: str,
    observations: list[dict[str, Any]] | None = None,
    error_code: str = "",
) -> int:
    from services.ipam_current_endpoint_observation_service import finish_current_endpoint_collection

    conn = get_db_connection()
    try:
        row_count = finish_current_endpoint_collection(
            conn,
            device_id=device_id,
            context_source=str(context["context_source"]),
            context_type=str(context["context_type"]),
            local_context_key=str(context["local_context_key"]),
            generation=generation,
            status=status,
            attempted_at=attempted_at,
            completed_at=completed_at,
            observations=observations or [],
            run_id=run_id,
            error_code=error_code,
        )
        conn.commit()
        return row_count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _scheduled_snmp_arp_failure_result(
    device_info: dict,
    *,
    contexts: list[dict[str, Any]],
    failure_class: str,
    error_message: str,
    run_id: str,
    persist_state: bool,
) -> dict[str, Any]:
    device_id = str(device_info.get("id") or "").strip()
    context_results = []
    if device_id and persist_state:
        for context in contexts:
            attempted_at = _beijing_now_iso()
            try:
                generation = _begin_scheduled_snmp_arp_context(
                    device_id=device_id, context=context,
                    attempted_at=attempted_at, run_id=run_id,
                )
                _finish_scheduled_snmp_arp_context(
                    device_id=device_id, context=context, generation=generation,
                    status="unsupported" if failure_class == "unsupported" else "failed",
                    attempted_at=attempted_at, completed_at=_beijing_now_iso(),
                    run_id=run_id, error_code=failure_class,
                )
                context_results.append({
                    "context_type": context["context_type"],
                    "local_context_key": context["local_context_key"],
                    "status": "unsupported" if failure_class == "unsupported" else "failed",
                })
            except Exception as exc:
                logger.warning(
                    "[ARP Sweep] Could not record SNMP context failure for %s (%s)",
                    device_info.get("hostname") or device_id,
                    type(exc).__name__,
                )
    return {
        "entries": [], "status": "failed", "failure_class": failure_class,
        "error_message": error_message, "transport": "snmp",
        "context_results": context_results, "run_id": run_id,
    }


def _collect_scheduled_snmp_arp_result(
    device_info: dict,
    *,
    collection_run_id: str = "",
) -> dict[str, Any]:
    """Collect and persist one current ARP snapshot per device-local context."""
    from services.snmp_service import collect_arp_table
    from services.vault_service import resolve_collector_credentials

    device_id = str(device_info.get("id") or "").strip()
    persist_state = bool(collection_run_id)
    run_id = str(collection_run_id or uuid.uuid4())
    fallback_context = [{
        "context_source": "snmp", "context_type": "unknown",
        "local_context_key": "", "local_context_name": "",
        "request_context_name": "",
    }]
    if not device_id:
        return {
            "entries": [], "status": "failed", "failure_class": "unsupported",
            "error_message": "Scheduled SNMP ARP collection requires a device id",
            "transport": "snmp", "context_results": [], "run_id": run_id,
        }

    try:
        resolved = resolve_collector_credentials(device_info)
    except Exception as exc:
        try:
            contexts = (
                _load_scheduled_snmp_arp_contexts(device_id, is_v3=None)
                if device_id else fallback_context
            )
        except Exception:
            contexts = fallback_context
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class=_classify_arp_failure(exc),
            error_message=f"SNMP credential resolution failed ({type(exc).__name__})",
            run_id=run_id, persist_state=persist_state,
        )

    snmp_profile = (
        (resolved.get("snmp") or {})
        if is_snmp_collection_enabled(device_info)
        else {}
    )
    version = str(snmp_profile.get("version") or "2c").strip().casefold()
    is_v3 = version in {"3", "v3", "snmpv3"}
    profile_context_name = str(snmp_profile.get("context_name") or "").strip() if is_v3 else ""
    try:
        contexts = _load_scheduled_snmp_arp_contexts(
            device_id, is_v3=is_v3, profile_context_name=profile_context_name,
        )
    except Exception as exc:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=fallback_context,
            failure_class="collection_failed",
            error_message=f"SNMP routing-context lookup failed ({type(exc).__name__})",
            run_id=run_id, persist_state=persist_state,
        )

    if device_info.get("_snmp_not_configured") or not snmp_profile.get("configured"):
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP credentials are not configured or collection is disabled",
            run_id=run_id, persist_state=persist_state,
        )

    target_ip = str(snmp_profile.get("server") or device_info.get("ip_address") or "").strip()
    if not target_ip:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP target address is unavailable",
            run_id=run_id, persist_state=persist_state,
        )
    port = int(snmp_profile.get("port") or 161)
    base_community = dict(snmp_profile) if is_v3 else str(snmp_profile.get("community") or "")
    if not is_v3 and not base_community:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP community is unavailable",
            run_id=run_id, persist_state=persist_state,
        )

    collected_contexts: list[dict[str, Any]] = []
    failed_contexts: list[dict[str, Any]] = []
    successful_entries: list[dict[str, Any]] = []
    for context in contexts:
        attempted_at = _beijing_now_iso()
        generation: int | None = None
        if persist_state:
            try:
                # Commit the current generation before issuing this context's SNMP request.
                generation = _begin_scheduled_snmp_arp_context(
                    device_id=device_id, context=context,
                    attempted_at=attempted_at, run_id=run_id,
                )
            except Exception as exc:
                failure_class = "collection_failed"
                failed_contexts.append({**context, "failure_class": failure_class})
                logger.warning(
                    "[ARP Sweep] Could not begin SNMP context collection for %s (%s)",
                    device_info.get("hostname") or device_id, type(exc).__name__,
                )
                continue

        context_community: str | dict[str, Any]
        if is_v3:
            context_community = dict(base_community)
            context_community["context_name"] = str(context["request_context_name"] or "")
        else:
            context_community = str(base_community)
        try:
            snmp_records = asyncio.run(
                collect_arp_table(
                    target_ip,
                    community=context_community,
                    port=port,
                    version=version,
                )
            )
            if not isinstance(snmp_records, list):
                raise RuntimeError("SNMP ARP collector returned an invalid snapshot")
            normalized_entries = []
            context_type = str(context["context_type"])
            context_key = str(context["local_context_key"])
            for record in snmp_records:
                normalized = _normalize_arp_record(record, device_info)
                if normalized is None:
                    raise RuntimeError("SNMP ARP table contained rows that could not be normalized")
                if context_type == "global":
                    normalized.update({
                        "context_source": "snmp",
                        "context_type": context_type,
                        "local_context_key": context_key,
                        "local_context_name": str(context.get("local_context_name") or ""),
                    })
                    normalized["vrf"] = "global"
                    normalized["vrf_context_status"] = "explicit_global"
                elif context_type == "vrf":
                    normalized.update({
                        "context_source": "snmp",
                        "context_type": context_type,
                        "local_context_key": context_key,
                        "local_context_name": str(context.get("local_context_name") or ""),
                    })
                    normalized["vrf"] = context_key
                    normalized["vrf_context_status"] = "explicit_vrf"
                else:
                    raw_key, raw_name = _raw_arp_local_context(record, context)
                    normalized.update({
                        "context_source": "snmp",
                        "context_type": "unknown",
                        "local_context_key": raw_key,
                        "local_context_name": raw_name,
                    })
                    # Keep a raw context key for review, but never feed a generic
                    # alias such as "global" back through the VRF normalizer.
                    normalized["vrf"] = ""
                    normalized["vrf_context_status"] = "unknown"
                normalized["observed_at"] = _beijing_now_iso()
                normalized_entries.append(normalized)

            unique_entries: dict[tuple[str, str, str, str], dict[str, Any]] = {}
            for entry in normalized_entries:
                unique_entries[(
                    entry["ip"], entry["mac"], entry.get("interface") or "",
                    str(entry.get("vlan") or ""),
                )] = entry
            normalized_entries = list(unique_entries.values())
            if context_type == "unknown":
                # The parser may expose a more specific local key than the
                # unknown request context. Close the pre-request reservation
                # first, then persist each raw-key group under its own unknown
                # identity for later manual mapping.
                grouped_by_raw_key: dict[str, list[dict[str, Any]]] = {}
                for entry in normalized_entries:
                    raw_key = str(entry.get("local_context_key") or "").strip()
                    grouped_by_raw_key.setdefault(raw_key, []).append(entry)
                reserved_key = str(context["local_context_key"] or "").strip()
                reserved_entries = grouped_by_raw_key.pop(reserved_key, [])
                if generation is not None:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status="scope_unknown", attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        observations=reserved_entries,
                    )
                successful_entries.extend(reserved_entries)
                collected_contexts.append({
                    "context_type": "unknown",
                    "local_context_key": reserved_key,
                    "status": "scope_unknown",
                    "entry_count": len(reserved_entries),
                })

                for raw_key, raw_entries in sorted(grouped_by_raw_key.items()):
                    raw_context = {
                        "context_source": "snmp",
                        "context_type": "unknown",
                        "local_context_key": raw_key,
                        "local_context_name": str(raw_entries[0].get("local_context_name") or ""),
                    }
                    raw_attempted_at = _beijing_now_iso()
                    raw_generation: int | None = None
                    try:
                        if persist_state:
                            # The parser-reported key is only known after the
                            # walk. The pre-request reservation above fences
                            # the request; this child generation stores the
                            # exact raw identity without promoting its type.
                            raw_generation = _begin_scheduled_snmp_arp_context(
                                device_id=device_id, context=raw_context,
                                attempted_at=raw_attempted_at, run_id=run_id,
                            )
                            _finish_scheduled_snmp_arp_context(
                                device_id=device_id, context=raw_context,
                                generation=raw_generation, status="scope_unknown",
                                attempted_at=raw_attempted_at,
                                completed_at=_beijing_now_iso(), run_id=run_id,
                                observations=raw_entries,
                            )
                    except Exception as raw_exc:
                        failure_class = _classify_arp_failure(raw_exc)
                        if raw_generation is not None:
                            try:
                                _finish_scheduled_snmp_arp_context(
                                    device_id=device_id, context=raw_context,
                                    generation=raw_generation,
                                    status="unsupported" if failure_class == "unsupported" else "failed",
                                    attempted_at=raw_attempted_at,
                                    completed_at=_beijing_now_iso(), run_id=run_id,
                                    error_code=failure_class,
                                )
                            except Exception as persist_exc:
                                logger.warning(
                                    "[ARP Sweep] Could not record raw SNMP context failure for %s (%s)",
                                    device_info.get("hostname") or device_id,
                                    type(persist_exc).__name__,
                                )
                        failed_contexts.append({
                            **raw_context, "failure_class": failure_class,
                        })
                        continue
                    successful_entries.extend(raw_entries)
                    collected_contexts.append({
                        "context_type": "unknown",
                        "local_context_key": raw_key,
                        "status": "scope_unknown",
                        "entry_count": len(raw_entries),
                    })
            else:
                if generation is not None:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status="complete", attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        observations=normalized_entries,
                    )
                successful_entries.extend(normalized_entries)
                collected_contexts.append({
                    "context_type": context_type,
                    "local_context_key": context_key,
                    "status": "complete",
                    "entry_count": len(normalized_entries),
                })
        except Exception as exc:
            failure_class = _classify_arp_failure(exc)
            status = "unsupported" if failure_class == "unsupported" else "failed"
            if generation is not None:
                try:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status=status, attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        error_code=failure_class,
                    )
                except Exception as persist_exc:
                    logger.warning(
                        "[ARP Sweep] Could not record SNMP context failure for %s (%s)",
                        device_info.get("hostname") or device_id,
                        type(persist_exc).__name__,
                    )
            failed_contexts.append({**context, "failure_class": failure_class})
            logger.info(
                "SNMP ARP context collection for %s failed (%s)",
                device_info.get("hostname") or device_id,
                type(exc).__name__,
            )

    context_results = collected_contexts + [
        {
            "context_type": context["context_type"],
            "local_context_key": context["local_context_key"],
            "status": context["failure_class"],
            "entry_count": 0,
        }
        for context in failed_contexts
    ]
    if failed_contexts:
        failure_class = str(failed_contexts[0]["failure_class"] or "collection_failed")
        error_message = f"SNMP ARP collection failed for {len(failed_contexts)} routing context(s)"
        if collected_contexts:
            # Successful context rows are already in the scoped current-state
            # projection; do not expose partial results to the IP-unique cache.
            return {
                "entries": [], "status": "partial", "failure_class": failure_class,
                "error_message": error_message, "transport": "snmp",
                "context_results": context_results, "run_id": run_id,
            }
        return {
            "entries": [], "status": "failed", "failure_class": failure_class,
            "error_message": error_message, "transport": "snmp",
            "context_results": context_results, "run_id": run_id,
        }
    return {
        "entries": successful_entries,
        "status": "success",
        "failure_class": "",
        "error_message": "",
        "transport": "snmp",
        "context_results": context_results,
        "run_id": run_id,
    }


def _collect_full_arp_result(
    device_info: dict,
    *,
    snmp_only: bool = False,
    collection_run_id: str = "",
) -> dict[str, Any]:
    """Collect one complete ARP snapshot; scheduled discovery can require SNMP only."""
    if snmp_only:
        return _collect_scheduled_snmp_arp_result(
            device_info, collection_run_id=collection_run_id,
        )
    try:
        from services.vault_service import resolve_collector_credentials
        from services.snmp_service import collect_arp_table

        resolved = resolve_collector_credentials(device_info)
        snmp_profile = (resolved.get('snmp') or {}) if is_snmp_collection_enabled(device_info) else {}
        if snmp_profile.get('configured'):
            version = str(snmp_profile.get('version') or '2c').strip().casefold()
            is_v3 = version in {'3', 'v3', 'snmpv3'}
            community_or_profile = dict(snmp_profile) if is_v3 else str(snmp_profile.get('community') or '')
            target_ip = str(snmp_profile.get('server') or device_info.get('ip_address') or '').strip()
            if target_ip and (is_v3 or community_or_profile):
                snmp_records = asyncio.run(
                    collect_arp_table(
                        target_ip,
                        community=community_or_profile,
                        port=int(snmp_profile.get('port') or 161),
                        version=version,
                    )
                )
                entries = [
                    normalized
                    for record in snmp_records
                    if (normalized := _normalize_arp_record(record, device_info))
                ]
                if entries and len(entries) == len(snmp_records):
                    return {
                        'entries': entries,
                        'status': 'success',
                        'failure_class': '',
                        'error_message': '',
                        'transport': 'snmp',
                    }
                raise RuntimeError('SNMP ARP table contained rows that could not be normalized')
    except Exception as exc:
        logger.info(
            "SNMP ARP collection for %s failed (%s)",
            device_info.get('hostname') or device_info.get('ip_address'),
            type(exc).__name__,
        )

    try:
        payload = collect_operational_data(
            device_info,
            categories=['arp'],
            policy_override_categories={'arp'} if device_info.get('_arp_policy_override') else None,
        )
    except Exception as exc:
        logger.warning(
            "[ARP Sweep] collection failed on %s: %s",
            device_info.get('hostname') or device_info.get('ip_address'),
            exc,
        )
        return {
            'entries': [],
            'status': 'failed',
            'failure_class': _classify_arp_failure(exc),
            'error_message': str(exc),
            'transport': 'ssh',
        }

    entries = []
    dev_label = device_info.get('hostname') or device_info.get('ip_address')
    dev_id = device_info.get('id')
    arp_category_found = False
    failure_class = ''
    error_message = ''
    for cat in payload.get('categories', []):
        if cat.get('key') != 'arp':
            continue
        arp_category_found = True
        if not cat.get('success'):
            logger.warning(
                "[ARP Sweep] %s ARP command failed: %s",
                dev_label,
                cat.get('error') or 'unknown error',
            )
            failure_class = _classify_arp_failure(cat.get('error'))
            error_message = str(cat.get('error') or 'ARP command failed')
            continue

        parse_status = str(cat.get('parse_status') or '').strip().lower()
        category_entries = []
        category_records = cat.get('records') or []
        if parse_status == 'matched' and category_records:
            category_entries = [
                normalized
                for rec in category_records
                if (normalized := _normalize_arp_record(rec, device_info))
            ]
            if len(category_entries) != len(category_records):
                failure_class = 'parse_incomplete'
                error_message = 'ARP parser returned rows that could not be normalized'
                continue

        # NTC/TextFSM records are normalized first.  If a platform's command
        # output is valid but its template is incomplete, use the conservative
        # vendor-neutral row parser as a fallback.
        if not category_entries and parse_status not in {'failed', 'device_error', 'timeout', 'unsupported_by_platform'}:
            for raw_output in cat.get('raw_outputs') or []:
                category_entries.extend(_parse_arp_output_fallback(raw_output.get('output', ''), device_info))

        entries.extend(category_entries)

        if not category_entries:
            command = ', '.join(cat.get('commands') or []) or 'unknown'
            raw_size = sum(len(str(item.get('output') or '')) for item in (cat.get('raw_outputs') or []))
            logger.warning(
                "[ARP Sweep] %s returned no parseable ARP entries (command=%s, parser=%s, raw_bytes=%d)",
                dev_label,
                command,
                cat.get('parser') or 'unknown',
                raw_size,
            )
            failure_class = failure_class or 'parse_incomplete'
            error_message = error_message or 'ARP command completed without a complete, parseable snapshot'

    # A device should not produce duplicate IP/MAC rows when both a custom
    # template and the raw fallback recognize the same line.
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in entries:
        unique[(entry['ip'], entry['mac'], entry.get('interface') or '')] = entry
    entries = list(unique.values())
    if not arp_category_found:
        return {
            'entries': [],
            'status': 'failed',
            'failure_class': 'unsupported',
            'error_message': 'ARP category was not collected for this device',
            'transport': 'ssh',
        }
    if failure_class:
        return {
            'entries': [],
            'status': 'failed',
            'failure_class': failure_class,
            'error_message': error_message,
            'transport': 'ssh',
        }
    if not entries:
        return {
            'entries': [],
            'status': 'failed',
            'failure_class': 'parse_incomplete',
            'error_message': 'ARP collection produced no complete records',
            'transport': 'ssh',
        }
    return {
        'entries': entries,
        'status': 'success',
        'failure_class': '',
        'error_message': '',
        'transport': 'ssh',
    }


def _collect_full_arp_from_device(device_info: dict) -> list[dict]:
    """Backward-compatible list-returning wrapper for existing callers."""
    return _collect_full_arp_result(device_info).get('entries', [])


def _persist_arp_device_entries(device_info: dict, entries: list[dict]) -> dict[str, Any]:
    """Atomically replace one device's successful ARP snapshot."""
    if not entries:
        return {'entry_count': 0, 'mac_changes': 0}

    device_id = str(device_info.get('id') or '')
    if not device_id:
        raise ValueError('ARP result has no device id')
    cached_at = _beijing_now_iso()
    now_ts = time.time()
    expires_at = now_ts + ARP_CACHE_TTL_SECONDS
    placeholder = '%s' if _USE_PG else '?'
    normalized_entries = [dict(entry) for entry in entries]
    for entry in normalized_entries:
        entry['source_device_id'] = device_id
        entry['source_device'] = device_info.get('hostname') or device_info.get('ip_address') or ''

    conn = get_db_connection()
    mac_changes: list[dict[str, Any]] = []
    try:
        old_rows = conn.execute(
            f'SELECT target_ip, mac, arp_source FROM arp_cache WHERE source_device_id = {placeholder}',
            (device_id,),
        ).fetchall()
        old_by_ip: dict[str, tuple[str, str]] = {}
        for row in old_rows:
            try:
                source = _json.loads(row['arp_source'] or '{}')
            except (TypeError, ValueError):
                source = {}
            old_by_ip[str(row['target_ip'])] = (str(row['mac'] or ''), str(source.get('device') or ''))

        mac_vlan_map: dict[str, str] = {}
        for row in conn.execute(
            f'SELECT mac_address, vlan_id FROM mac_table WHERE device_id = {placeholder} AND vlan_id IS NOT NULL',
            (device_id,),
        ).fetchall():
            mac_key = _normalize_mac(row['mac_address'])
            vlan_value = _parse_vlan_id(row['vlan_id'])
            if mac_key and vlan_value is not None:
                mac_vlan_map.setdefault(mac_key, str(vlan_value))

        conn.execute(f'DELETE FROM arp_table WHERE device_id = {placeholder}', (device_id,))
        conn.execute(f'DELETE FROM arp_cache WHERE source_device_id = {placeholder}', (device_id,))

        for entry in normalized_entries:
            if not entry.get('vlan') and mac_vlan_map.get(entry.get('mac', '')):
                entry['vlan'] = mac_vlan_map[entry['mac']]
                entry['vlan_source'] = 'mac_table'
            vlan_id = _parse_vlan_id(entry.get('vlan')) or parse_vlan_id_from_interface(entry.get('interface'))
            source_dict = {
                'device_id': device_id,
                'device': entry.get('source_device') or '',
                'interface': entry.get('interface') or '',
                'vlan': entry.get('vlan') or '',
                'vlan_source': entry.get('vlan_source') or 'unknown',
                'vrf': entry.get('vrf') or '',
                'vrf_context_status': entry.get('vrf_context_status') or 'unknown',
            }
            conn.execute(
                f'''INSERT INTO arp_cache
                    (target_ip, mac, vlan_id, arp_source, cached_at, expires_at, source_device_id)
                    VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})
                    ON CONFLICT(target_ip) DO UPDATE SET
                        mac = excluded.mac, vlan_id = excluded.vlan_id,
                        arp_source = excluded.arp_source, cached_at = excluded.cached_at,
                        expires_at = excluded.expires_at, source_device_id = excluded.source_device_id''',
                (
                    entry['ip'], entry['mac'], vlan_id, _json.dumps(source_dict),
                    cached_at, expires_at, device_id,
                ),
            )
            conn.execute(
                f'''INSERT INTO arp_table
                    (id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated)
                    VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})''',
                (
                    str(uuid.uuid4()), device_id, entry['ip'], entry['mac'],
                    entry.get('interface') or '', vlan_id, cached_at,
                ),
            )
            old = old_by_ip.get(str(entry['ip']))
            if old and old[0] != entry['mac']:
                mac_changes.append({
                    'ip': entry['ip'],
                    'old_mac': old[0],
                    'new_mac': entry['mac'],
                    'old_vendor': lookup_vendor(old[0]),
                    'new_vendor': lookup_vendor(entry['mac']),
                    'old_device': old[1],
                    'new_device': entry.get('source_device') or '',
                })
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    with _ARP_CACHE_LOCK:
        for entry in normalized_entries:
            _ARP_CACHE[entry['ip']] = {
                'target_ip': entry['ip'],
                'mac': entry['mac'],
                'arp_source': {
                    'device_id': device_id,
                    'device': entry.get('source_device') or '',
                    'interface': entry.get('interface') or '',
                    'vrf': entry.get('vrf') or '',
                    'vrf_context_status': entry.get('vrf_context_status') or 'unknown',
                },
                'cached_at': cached_at,
                'created_at_epoch': now_ts,
                'expires_at': expires_at,
            }
        _prune_memory_cache(now_ts)

    if mac_changes:
        conn = get_db_connection()
        try:
            conn.executemany(
                f'''INSERT INTO mac_change_log
                    (ip, old_mac, new_mac, old_vendor, new_vendor, old_device, new_device, detected_at)
                    VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})''',
                [
                    (
                        change['ip'], change['old_mac'], change['new_mac'],
                        change['old_vendor'], change['new_vendor'], change['old_device'],
                        change['new_device'], cached_at,
                    )
                    for change in mac_changes
                ],
            )
            conn.commit()
        finally:
            conn.close()
    return {'entry_count': len(normalized_entries), 'mac_changes': len(mac_changes)}


def _run_arp_sweep_locked(device_ids: set[str] | None = None) -> dict[str, Any]:
    """
    后台 ARP 采集通过 SNMP 完整读取候选设备，失败时保留上次完整快照。
    调用方必须持有 ARP sweep 的共享数据库租约。
    """
    logger.info("[ARP Sweep] Starting full ARP table collection...")
    t0 = time.time()

    collection_run_id = str(uuid.uuid4())
    gateway_devices, total_eligible, skipped_backoff = _load_arp_sweep_devices(collection_run_id, device_ids)
    # ARP 采集不按角色排除——access 路由器同样拥有 ARP 表
    if not gateway_devices:
        if total_eligible and skipped_backoff:
            logger.info(
                "[ARP Sweep] All %d eligible device(s) are in retry backoff after earlier failures; skipping this sweep",
                total_eligible,
            )
        else:
            logger.info("[ARP Sweep] No eligible devices, skipping")
        return {
            'eligible_devices': 0,
            'total_eligible_devices': total_eligible,
            'skipped_backoff_devices': skipped_backoff,
            'collection_run_id': collection_run_id,
            'batch_size': 0,
            'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
            'devices_with_entries': 0,
            'collected_entries': 0,
            'device_results': [],
        }

    logger.info(
        "[ARP Sweep] %s ARP-capable device(s) selected from %s eligible device(s); %s in retry backoff",
        len(gateway_devices), total_eligible, skipped_backoff,
    )

    all_entries: list[dict] = []
    device_results: list[dict[str, Any]] = []
    successful_device_ids: set[str] = set()
    workers = _calc_arp_sweep_workers(len(gateway_devices))

    state_by_device = _load_arp_collection_state()
    status_updates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {
            executor.submit(
                _collect_full_arp_result,
                dev,
                snmp_only=True,
                collection_run_id=collection_run_id,
            ): dev
            for dev in gateway_devices
        }
        for future in as_completed(future_map):
            dev = future_map[future]
            try:
                result = future.result()
                entries = result.get('entries', [])
                result_status = result.get('status') or 'failed'
                failure_class = result.get('failure_class') or ''
                error_message = result.get('error_message') or ''
                transport = str(result.get('transport') or 'ssh')
                # Scoped current-state snapshots may have succeeded for some
                # contexts while the device is still partial. Keep those rows
                # out of the IP-unique legacy cache, which can only replace a
                # complete whole-device snapshot.
                legacy_entries = entries if result_status == 'success' else []
                all_entries.extend(legacy_entries)
                if result_status == 'success' and dev.get('id'):
                    successful_device_ids.add(str(dev['id']))
                previous_failures = int(
                    state_by_device.get(str(dev.get('id') or ''), {}).get('consecutive_failures') or 0
                )
                failure_count = previous_failures + 1 if result_status != 'success' else 0
                retry_at = None
                circuit_state = 'closed'
                if result_status != 'success':
                    delay = _arp_retry_delay(failure_class, failure_count)
                    retry_at = (
                        datetime.now(timezone.utc) + timedelta(seconds=delay)
                    ).replace(microsecond=0).isoformat()
                    circuit_state = 'open' if failure_count >= _ARP_CIRCUIT_OPEN_AFTER else 'backoff'
                status_updates.append({
                    'device_id': str(dev.get('id') or ''),
                    'collector': 'arp',
                    'status': 'success' if result_status == 'success' else 'failed',
                    'transport': transport,
                    'source': 'arp_sweep',
                    'coverage_total': len(legacy_entries),
                    'coverage_supported': 1 if result_status == 'success' else 0,
                    'error_code': failure_class,
                    'error_message': error_message,
                    'next_retry_at': retry_at,
                    'failure_class': failure_class,
                    'circuit_state': circuit_state,
                    'metadata': {
                        'collection_run_id': collection_run_id,
                        'entry_count': len(legacy_entries),
                        'failure_count': failure_count,
                    },
                })
                device_results.append({
                    'device_id': dev.get('id'),
                    'device': dev.get('hostname') or dev.get('ip_address'),
                    'entry_count': len(legacy_entries),
                    'transport': transport,
                    'status': 'success' if result_status == 'success' and legacy_entries else (
                        'no_data' if result_status == 'success' else 'failed'
                    ),
                    'failure_class': failure_class,
                })
            except Exception as exc:
                logger.warning("[ARP Sweep] Error from %s: %s", dev.get('hostname') or dev.get('ip_address'), exc)
                failure_class = _classify_arp_failure(exc)
                previous_failures = int(
                    state_by_device.get(str(dev.get('id') or ''), {}).get('consecutive_failures') or 0
                )
                failure_count = previous_failures + 1
                retry_at = (
                    datetime.now(timezone.utc)
                    + timedelta(seconds=_arp_retry_delay(failure_class, failure_count))
                ).replace(microsecond=0).isoformat()
                status_updates.append({
                    'device_id': str(dev.get('id') or ''),
                    'collector': 'arp',
                    'status': 'failed',
                    'transport': 'snmp',
                    'source': 'arp_sweep',
                    'coverage_total': 0,
                    'coverage_supported': 0,
                    'error_code': failure_class,
                    'error_message': str(exc),
                    'next_retry_at': retry_at,
                    'failure_class': failure_class,
                    'circuit_state': 'open' if failure_count >= _ARP_CIRCUIT_OPEN_AFTER else 'backoff',
                    'metadata': {
                        'collection_run_id': collection_run_id,
                        'entry_count': 0,
                        'failure_count': failure_count,
                    },
                })
                device_results.append({
                    'device_id': dev.get('id'),
                    'device': dev.get('hostname') or dev.get('ip_address'),
                    'entry_count': 0,
                    'transport': 'snmp',
                    'status': 'failed',
                    'failure_class': failure_class,
                })

    record_collection_results(status_updates)

    if not all_entries and not successful_device_ids:
        logger.info("[ARP Sweep] No ARP entries collected")
        complete_collector_sweep(
            'arp',
            run_id=collection_run_id,
            successful_devices=sum(1 for item in device_results if item.get('status') == 'success'),
            failed_devices=sum(1 for item in device_results if item.get('status') == 'failed'),
            collected_entries=0,
        )
        return {
            'eligible_devices': len(gateway_devices),
            'total_eligible_devices': total_eligible,
            'skipped_backoff_devices': skipped_backoff,
            'collection_run_id': collection_run_id,
            'batch_size': len(gateway_devices),
            'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
            'devices_with_entries': 0,
            'collected_entries': 0,
            'device_results': sorted(device_results, key=lambda item: item.get('device') or ''),
        }

    # ── MAC 变更检测 ──
    # 先读取旧的 ARP 缓存快照，用于和本次采集结果比较
    old_arp_map: dict[str, tuple[str, str]] = {}  # ip → (mac, device)
    try:
        conn = get_db_connection()
        try:
            for row in conn.execute('SELECT target_ip, mac, arp_source FROM arp_cache').fetchall():
                src = _json.loads(row['arp_source'] or '{}')
                old_arp_map[row['target_ip']] = (row['mac'], src.get('device', ''))
        finally:
            conn.close()
    except Exception:
        pass

    mac_changes: list[dict] = []
    for e in all_entries:
        old = old_arp_map.get(e['ip'])
        if old and old[0] != e['mac']:
            mac_changes.append({
                'ip': e['ip'],
                'old_mac': old[0],
                'new_mac': e['mac'],
                'old_vendor': lookup_vendor(old[0]),
                'new_vendor': lookup_vendor(e['mac']),
                'old_device': old[1],
                'new_device': e['source_device'],
            })

    # 批量写入 L1 + L2
    now_ts = time.time()
    cached_at = _beijing_now_iso()
    expires_at = now_ts + ARP_CACHE_TTL_SECONDS

    # L2: 批量 upsert 配置数据库
    try:
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM arp_cache WHERE expires_at <= ?', (now_ts,))
            if successful_device_ids:
                for device_id in successful_device_ids:
                    conn.execute('DELETE FROM arp_table WHERE device_id = ?', (device_id,))
                stale_cache_ips: list[str] = []
                for cache_row in conn.execute('SELECT target_ip, arp_source FROM arp_cache').fetchall():
                    try:
                        source = _json.loads(cache_row['arp_source'] or '{}')
                    except (TypeError, ValueError):
                        source = {}
                    if str(source.get('device_id') or '') in successful_device_ids:
                        stale_cache_ips.append(str(cache_row['target_ip']))
                for target_ip in stale_cache_ips:
                    conn.execute('DELETE FROM arp_cache WHERE target_ip = ?', (target_ip,))
            mac_vlan_map: dict[tuple[str, str], str] = {}
            for mac_row in conn.execute('SELECT device_id, mac_address, vlan_id FROM mac_table WHERE vlan_id IS NOT NULL').fetchall():
                mac_key = _normalize_mac(mac_row['mac_address'])
                vlan_value = _parse_vlan_id(mac_row['vlan_id'])
                if mac_key and vlan_value is not None:
                    mac_vlan_map.setdefault((str(mac_row['device_id']), mac_key), str(vlan_value))
            for e in all_entries:
                if not e.get('vlan'):
                    learned_vlan = mac_vlan_map.get((str(e.get('source_device_id')), e['mac']))
                    if learned_vlan:
                        e['vlan'] = learned_vlan
                        e['vlan_source'] = 'mac_table'
                vlan_id = _parse_vlan_id(e.get('vlan')) or parse_vlan_id_from_interface(e.get('interface'))
                if vlan_id is not None and not e.get('vlan'):
                    e['vlan'] = str(vlan_id)
                    e['vlan_source'] = 'arp_interface'
                source_dict = {
                    'device_id': e['source_device_id'],
                    'device': e['source_device'],
                    'interface': e['interface'],
                    'vlan': e.get('vlan', ''),
                    'vlan_source': e.get('vlan_source', 'unknown'),
                    'vrf': e.get('vrf') or '',
                    'vrf_context_status': e.get('vrf_context_status') or 'unknown',
                }
                conn.execute(
                    '''INSERT INTO arp_cache (target_ip, mac, vlan_id, arp_source, cached_at, expires_at, source_device_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(target_ip) DO UPDATE SET
                           mac = excluded.mac,
                           vlan_id = excluded.vlan_id,
                           arp_source = excluded.arp_source,
                           cached_at = excluded.cached_at,
                           expires_at = excluded.expires_at,
                           source_device_id = excluded.source_device_id''',
                     (e['ip'], e['mac'], vlan_id, _json.dumps(source_dict), cached_at, expires_at, str(e.get('source_device_id') or '')),
                )
                
                # Bulk update to arp_table as well
                dev_id = e['source_device_id']
                if not dev_id:
                    dev_label = e['source_device']
                    if dev_label:
                        d_row = conn.execute("SELECT id FROM devices WHERE hostname = ? OR ip_address = ?", (dev_label, dev_label)).fetchone()
                        if d_row:
                            dev_id = d_row['id']
                if not dev_id:
                    d_row = conn.execute("SELECT id FROM devices LIMIT 1").fetchone()
                    if d_row:
                        dev_id = d_row['id']
                if dev_id:
                    conn.execute(
                        '''INSERT INTO arp_table (id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated)
                           VALUES (?, ?, ?, ?, ?, ?, ?)''',
                        (str(uuid.uuid4()), dev_id, e['ip'], e['mac'], e['interface'] or '', vlan_id, cached_at)
                    )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logger.error(f"[ARP Sweep] DB batch write error: {exc}")

    # L1: 批量写入内存
    with _ARP_CACHE_LOCK:
        for e in all_entries:
            _ARP_CACHE[e['ip']] = {
                'target_ip': e['ip'],
                'mac': e['mac'],
                'arp_source': {
                    'device_id': e['source_device_id'],
                    'device': e['source_device'],
                    'interface': e['interface'],
                    'vrf': e.get('vrf') or '',
                    'vrf_context_status': e.get('vrf_context_status') or 'unknown',
                },
                'cached_at': cached_at,
                'created_at_epoch': now_ts,
                'expires_at': expires_at,
            }
        _prune_memory_cache(now_ts)

    elapsed = round(time.time() - t0, 1)
    # 写入 MAC 变更日志
    if mac_changes:
        detected_at = cached_at
        try:
            conn = get_db_connection()
            try:
                for c in mac_changes:
                    conn.execute(
                        '''INSERT INTO mac_change_log (ip, old_mac, new_mac, old_vendor, new_vendor, old_device, new_device, detected_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                        (c['ip'], c['old_mac'], c['new_mac'], c['old_vendor'], c['new_vendor'], c['old_device'], c['new_device'], detected_at),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            logger.error(f"[ARP Sweep] MAC change log write error: {exc}")
        logger.warning(f"[ARP Sweep] Detected {len(mac_changes)} MAC address changes")
    complete_collector_sweep(
        'arp',
        run_id=collection_run_id,
        successful_devices=sum(
            1 for item in device_results if item.get('status') in {'success', 'no_data'}
        ),
        failed_devices=sum(1 for item in device_results if item.get('status') == 'failed'),
        collected_entries=len(all_entries),
    )
    logger.info(f"[ARP Sweep] Collected {len(all_entries)} entries from {len(gateway_devices)} devices in {elapsed}s")
    return {
        'eligible_devices': len(gateway_devices),
        'total_eligible_devices': total_eligible,
        'skipped_backoff_devices': skipped_backoff,
        'collection_run_id': collection_run_id,
        'batch_size': len(gateway_devices),
        'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
        'devices_with_entries': sum(1 for item in device_results if item.get('entry_count', 0) > 0),
        'collected_entries': len(all_entries),
        'device_results': sorted(device_results, key=lambda item: item.get('device') or ''),
        'elapsed_seconds': elapsed,
    }


def run_arp_sweep(device_ids: set[str] | None = None) -> dict[str, Any]:
    """Acquire a cross-process lease shared by scheduled, manual, and NSOT sweeps."""
    lease_seconds = max(60, ARP_SWEEP_INTERVAL_SECONDS * 2)
    lease = acquire_scheduler_lock('arp_sweep_collection', expire_seconds=lease_seconds)
    if lease is None:
        logger.info("[ARP Sweep] Collection lease unavailable or another sweep is active; skipping this trigger.")
        return {
            'eligible_devices': 0,
            'total_eligible_devices': 0,
            'skipped_backoff_devices': 0,
            'collection_run_id': None,
            'batch_size': 0,
            'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
            'devices_with_entries': 0,
            'collected_entries': 0,
            'device_results': [],
            'skipped': True,
            'skip_reason': 'already_running_or_lock_unavailable',
        }

    with lease:
        return _run_arp_sweep_locked(device_ids=device_ids)


async def run_arp_sweep_async():
    """Run the synchronous sweep in a worker thread for HTTP callers."""
    return await asyncio.to_thread(run_arp_sweep)


def dispatch_arp_sweep() -> dict[str, Any]:
    """Queue one bounded ARP batch for the process-safe worker pool."""
    collection_run_id = str(uuid.uuid4())
    devices, total_eligible, skipped_backoff = _load_arp_sweep_devices(collection_run_id)
    if not devices:
        return {
            'collection_run_id': collection_run_id,
            'total_eligible_devices': total_eligible,
            'skipped_backoff_devices': skipped_backoff,
            'batch_size': 0,
            'queued_devices': 0,
            'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
        }
    payload_by_device = {
        str(device.get('id')): {
            'arp_policy_override': bool(device.get('_arp_policy_override')),
        }
        for device in devices
        if device.get('id')
    }
    queued = enqueue_tasks(
        'arp',
        run_id=collection_run_id,
        device_ids=[str(device['id']) for device in devices if device.get('id')],
        payload_by_device=payload_by_device,
    )
    logger.info(
        '[ARP Dispatch] queued %s device task(s) for run %s; %s in backoff',
        queued, collection_run_id, skipped_backoff,
    )
    return {
        'collection_run_id': collection_run_id,
        'total_eligible_devices': total_eligible,
        'skipped_backoff_devices': skipped_backoff,
        'batch_size': len(devices),
        'queued_devices': queued,
        'max_batch_size': ARP_MAX_DEVICES_PER_SWEEP,
    }


# ── 全量 ARP 表查询 ────────────────────────────────────────────────

def get_arp_table() -> dict[str, Any]:
    """查询 PostgreSQL ARP 事实表，并兼容定位缓存中的临时条目。"""
    now_ts = time.time()
    entries_by_ip: dict[str, dict[str, Any]] = {}
    mac_vlan_map: dict[tuple[str, str], int] = {}
    try:
        conn = get_db_connection()
        try:
            for mac_row in conn.execute(
                'SELECT device_id, mac_address, vlan_id FROM mac_table WHERE vlan_id IS NOT NULL'
            ).fetchall():
                mac_key = _normalize_mac(mac_row['mac_address'])
                vlan_value = _parse_vlan_id(mac_row['vlan_id'])
                if mac_key and vlan_value is not None:
                    mac_vlan_map.setdefault((str(mac_row['device_id']), mac_key), vlan_value)
            cache_rows = conn.execute(
                'SELECT target_ip, mac, vlan_id, arp_source, cached_at, expires_at '
                'FROM arp_cache WHERE expires_at > ? ORDER BY target_ip',
                (now_ts,),
            ).fetchall()
            for row in cache_rows:
                source = _json.loads(row['arp_source'] or '{}')
                mac_raw = _normalize_mac(row['mac'])
                if not mac_raw:
                    continue
                vlan_id = row['vlan_id'] or _parse_vlan_id(source.get('vlan'))
                if vlan_id is None:
                    vlan_id = mac_vlan_map.get((str(source.get('device_id') or ''), mac_raw))
                entries_by_ip[row['target_ip']] = {
                    'ip': row['target_ip'],
                    'mac': _format_mac(mac_raw),
                    'mac_raw': mac_raw,
                    'vlan': str(vlan_id or ''),
                    'vlan_id': vlan_id,
                    'vlan_source': source.get('vlan_source') or ('mac_table' if vlan_id else 'unknown'),
                    'vrf': str(source.get('vrf') or ''),
                    'vrf_context_status': str(source.get('vrf_context_status') or 'unknown'),
                    'vendor': lookup_vendor(mac_raw),
                    'interface': source.get('interface', ''),
                    'device': source.get('device', ''),
                    'device_id': source.get('device_id'),
                    'cached_at': row['cached_at'],
                    'ttl_remaining': max(0, int(row['expires_at'] - now_ts)),
                    'age_seconds': _age_seconds(row['cached_at']),
                    'freshness': 'fresh' if row['expires_at'] > now_ts else 'stale',
                    'source': 'arp_cache',
                }

            # arp_table is the persistent PostgreSQL source used by NSOT and
            # scheduled endpoint collection.  Older code only read arp_cache,
            # which made this page show zero even when arp_table had records.
            arp_rows = conn.execute(
                'SELECT a.ip_address, a.mac_address, a.interface_name, a.vlan_id, a.device_id, '
                'a.last_updated, d.hostname AS device_hostname '
                'FROM arp_table a LEFT JOIN devices d ON d.id = a.device_id '
                'ORDER BY a.ip_address, a.last_updated DESC'
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        arp_rows = []

    for row in arp_rows:
        ip_addr = str(row['ip_address'] or '').strip()
        mac_raw = _normalize_mac(row['mac_address'])
        if not ip_addr or not mac_raw or ip_addr in entries_by_ip:
            continue
        vlan_id = row['vlan_id'] or mac_vlan_map.get((str(row['device_id'] or ''), mac_raw))
        entries_by_ip[ip_addr] = {
            'ip': ip_addr,
            'mac': _format_mac(mac_raw),
            'mac_raw': mac_raw,
            'vlan': str(vlan_id or ''),
            'vlan_id': vlan_id,
            'vlan_source': 'arp_table' if row['vlan_id'] else ('mac_table' if vlan_id else 'unknown'),
            'vrf': '',
            'vrf_context_status': 'unknown',
            'vendor': lookup_vendor(mac_raw),
            'interface': row['interface_name'] or '',
            'device': row['device_hostname'] or '',
            'device_id': row['device_id'],
            'cached_at': row['last_updated'],
            'ttl_remaining': 0,
            'age_seconds': _age_seconds(row['last_updated']),
            'freshness': (
                'fresh' if _age_seconds(row['last_updated']) is not None and _age_seconds(row['last_updated']) <= ARP_CACHE_TTL_SECONDS
                else 'stale' if _age_seconds(row['last_updated']) is not None else 'unknown'
            ),
            'source': 'arp_table',
        }

    entries = sorted(entries_by_ip.values(), key=lambda item: item['ip'])

    # Distinguish "stale because the device is not in the ARP collection
    # scope" (core/transit/firewall without endpoint segments) from genuinely
    # expired data on in-scope devices, so operators don't read it as offline.
    scope_ids = _arp_collection_scope_device_ids()
    out_of_scope_count = 0
    for item in entries:
        dev_id = str(item.get('device_id') or '').strip()
        if scope_ids is None or not dev_id:
            item['collection_scope'] = 'unknown'
        elif dev_id in scope_ids:
            item['collection_scope'] = 'in_scope'
        else:
            item['collection_scope'] = 'out_of_scope'
            out_of_scope_count += 1

    return {
        'total': len(entries),
        'out_of_scope_total': out_of_scope_count,
        'ttl_seconds': ARP_CACHE_TTL_SECONDS,
        'sweep_interval_seconds': ARP_SWEEP_INTERVAL_SECONDS,
        'entries': entries,
        'timestamp': _beijing_now_iso(),
    }


async def get_arp_table_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_arp_table)


# ── MAC 变更日志查询 ────────────────────────────────────────────────

def get_mac_changes(limit: int = 200, offset: int = 0) -> dict[str, Any]:
    """查询 MAC 变更记录的一页，同时返回完整匹配总数。"""
    safe_limit = max(1, min(int(limit), 1000))
    safe_offset = max(0, int(offset))
    total = 0
    try:
        conn = get_db_connection()
        try:
            count_row = conn.execute('SELECT COUNT(*) AS total FROM mac_change_log').fetchone()
            total = int(count_row['total'] or 0) if count_row else 0
            rows = conn.execute(
                'SELECT id, ip, old_mac, new_mac, old_vendor, new_vendor, old_device, new_device, detected_at '
                'FROM mac_change_log ORDER BY detected_at DESC, id DESC LIMIT ? OFFSET ?',
                (safe_limit, safe_offset),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = []
    for row in rows:
        entries.append({
            'id': row['id'],
            'ip': row['ip'],
            'old_mac': _format_mac(row['old_mac']),
            'new_mac': _format_mac(row['new_mac']),
            'old_mac_raw': row['old_mac'],
            'new_mac_raw': row['new_mac'],
            'old_vendor': row['old_vendor'],
            'new_vendor': row['new_vendor'],
            'old_device': row['old_device'],
            'new_device': row['new_device'],
            'detected_at': row['detected_at'],
        })
    return {
        'total': total,
        'entries': entries,
        'timestamp': _beijing_now_iso(),
    }


async def get_mac_changes_async(limit: int = 200, offset: int = 0) -> dict[str, Any]:
    return await asyncio.to_thread(get_mac_changes, limit, offset)


# === RESTORED MISSING FUNCTIONS ===


def lookup_neighbor_device(conn, neighbor_host: str, next_hop_ip: str) -> dict | None:
    """在设备表和 IPAM 表中根据主机名或 IP 地址查找匹配的设备。"""
    if neighbor_host:
        h = neighbor_host.strip().lower()
        row = conn.execute(
            "SELECT id, hostname, role, platform, ip_address FROM devices WHERE LOWER(hostname) = ? OR LOWER(hostname) LIKE ?",
            (h, h + ".%")
        ).fetchone()
        if row:
            return dict(row)

    if next_hop_ip and next_hop_ip != "directly connected" and next_hop_ip != "local":
        ip = next_hop_ip.strip()
        row = conn.execute(
            "SELECT id, hostname, role, platform, ip_address FROM devices WHERE TRIM(ip_address) = ?",
            (ip,)
        ).fetchone()
        if row:
            return dict(row)

        row_ip = conn.execute(
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM ip_addresses ip "
            "JOIN devices d ON ip.device_id = d.id "
            "WHERE TRIM(ip.address) = ?", (ip,)
        ).fetchone()
        if row_ip:
            return dict(row_ip)

        row_inv = conn.execute(
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM ip_inventory inv "
            "JOIN devices d ON inv.device_id = d.id "
            "WHERE TRIM(inv.ip) = ?", (ip,)
        ).fetchone()
        if row_inv:
            return dict(row_inv)

    return None


def _get_cached_endpoint(ip: str) -> dict[str, Any] | None:
    """从配置数据库 network_endpoints 事实表中查询终端。"""
    try:
        conn = get_db_connection()
        try:
            row = conn.execute(
                'SELECT ne.id, ne.ip, ne.mac, ne.hostname, ne.vendor, ne.os_type, ne.asset_type, '
                'ne.switch_id, ne.switch_port, ne.vlan, ne.vrf, ne.site, ne.source_type, '
                'ne.confidence, ne.first_seen, ne.last_seen, ne.is_active, '
                'd.hostname AS switch_name, '
                "COALESCE(s.site_name, s.site_code, NULLIF(ne.site, ''), '未分配站点') AS site_name "
                'FROM network_endpoints ne '
                'LEFT JOIN devices d ON d.id = ne.switch_id '
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                'WHERE ne.ip = ? AND ne.is_active = 1',
                (ip,),
            ).fetchone()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"[IPLocator] get cached endpoint error: {e}")
        return None

    if not row:
        return None

    res = dict(row)
    if 'device_id' not in res and 'switch_id' in res:
        res['device_id'] = res['switch_id']
    if 'switch_port' in res:
        res['port'] = res['switch_port']
    res['switch_name'] = res.get('switch_name') or res.get('switch_id') or ''
    res['site'] = res.get('site_name') or res.get('site') or '未分配站点'
    return res


def _resolve_endpoint_site_id(
    conn,
    device_id: str | None = None,
    site_hint: str | None = None,
) -> str:
    """Resolve an endpoint observation to the CMDB's canonical site id.

    Endpoint rows are derived observations.  The switch hostname (or the
    device label carried by an ARP record) is evidence about *which device*
    supplied the observation, but it is not a site identifier.  Prefer the
    linked physical asset's site, then the device's normalized site, and only
    accept legacy device text after it resolves to an existing ``sites`` row.
    A caller supplied hint is considered only when the device itself is not
    present in the CMDB; this keeps an unassigned device from being assigned
    by a stale hostname in a collector payload.
    """

    def lookup_site(candidate: object) -> str:
        value = str(candidate or '').strip()
        if not value:
            return ''
        rows = conn.execute(
            """SELECT id, site_code, site_name
               FROM sites
               WHERE id = ? OR site_code = ? OR site_name = ?""",
            (value, value, value),
        ).fetchall()
        if not rows:
            return ''
        # site_code is unique in the schema.  site_name is not, so only use
        # a name when it identifies exactly one directory row; otherwise the
        # observation remains unassigned instead of selecting arbitrarily.
        for row in rows:
            if row['id'] == value:
                return str(row['id']).strip()
        for row in rows:
            if row['site_code'] == value:
                return str(row['id']).strip()
        name_matches = [row for row in rows if row['site_name'] == value]
        if len(name_matches) == 1:
            return str(name_matches[0]['id']).strip()
        return ''

    normalized_device_id = str(device_id or '').strip()
    if normalized_device_id:
        device_row = conn.execute(
            """SELECT pa.site_id AS asset_site_id,
                      d.site_id AS device_site_id,
                      d.site AS legacy_site
               FROM devices d
               LEFT JOIN physical_assets pa ON pa.id = d.asset_id
               WHERE d.id = ?""",
            (normalized_device_id,),
        ).fetchone()
        if device_row:
            # physical_assets.site_id is the canonical placement when a
            # device is linked to an asset.  devices.site_id remains the
            # fallback for legacy/unlinked device rows.
            for candidate in (
                device_row['asset_site_id'],
                device_row['device_site_id'],
                device_row['legacy_site'],
            ):
                resolved = lookup_site(candidate)
                if resolved:
                    return resolved
            # A known CMDB device with no valid placement is explicitly
            # unassigned; never promote a collector hostname hint.
            return ''

    # Direct callers without a device row may still supply a canonical
    # site id/code/name.  It must resolve through the sites directory.
    return lookup_site(site_hint)


def _load_endpoint_device_contexts(conn, device_ids: set[str]) -> dict[str, dict[str, Any]]:
    """Resolve source devices to tenant/site scope without using hostnames as sites."""
    normalized_ids = sorted({str(value or '').strip() for value in device_ids if str(value or '').strip()})
    if not normalized_ids:
        return {}
    placeholders = ','.join('?' for _ in normalized_ids)
    device_rows = conn.execute(
        f"SELECT id, tenant_id, ip_address FROM devices WHERE id IN ({placeholders})",
        tuple(normalized_ids),
    ).fetchall()
    site_tenants = {
        str(row['id']): str(row['tenant_id'] or '')
        for row in conn.execute('SELECT id, tenant_id FROM sites').fetchall()
    }
    contexts: dict[str, dict[str, Any]] = {}
    for row in device_rows:
        device_id = str(row['id'] or '')
        site_id = _resolve_endpoint_site_id(conn, device_id)
        device_tenant = str(row['tenant_id'] or '').strip()
        site_tenant = str(site_tenants.get(site_id) or '').strip() if site_id else ''
        scope_conflict = bool(device_tenant and site_tenant and device_tenant != site_tenant)
        contexts[device_id] = {
            'tenant_id': device_tenant or site_tenant or DEFAULT_TENANT_ID,
            'site_id': site_id,
            'scope_valid': bool(site_id) and not scope_conflict,
            'device_ip': _canonical_endpoint_ip(row['ip_address']),
        }
    return contexts


def _endpoint_scope_relation(conn, existing: dict[str, Any], incoming: dict[str, Any]) -> str:
    """Compare terminal-cache scopes without treating missing VRF as global."""
    existing_site_id = _resolve_endpoint_site_id(conn, None, existing.get('site'))
    incoming_site_id = str(incoming.get('site') or '').strip()

    existing_site_tenant = ''
    if existing_site_id:
        site_row = conn.execute('SELECT tenant_id FROM sites WHERE id = ?', (existing_site_id,)).fetchone()
        existing_site_tenant = str(site_row['tenant_id'] or '').strip() if site_row else ''
    existing_device_id = str(existing.get('switch_id') or '').strip()
    existing_device_tenant = ''
    if existing_device_id:
        device_row = conn.execute(
            'SELECT tenant_id FROM devices WHERE id = ?', (existing_device_id,),
        ).fetchone()
        existing_device_tenant = str(device_row['tenant_id'] or '').strip() if device_row else ''
    existing_tenant_id = existing_site_tenant or existing_device_tenant or DEFAULT_TENANT_ID
    incoming_tenant_id = str(incoming.get('tenant_id') or DEFAULT_TENANT_ID).strip()
    # `network_endpoints.vrf` stores the canonical literal `global` when the
    # source explicitly reported the default/global table. This legacy table
    # does not store vrf_context_status separately, so recover that persisted
    # sentinel here; raw observation rows still require explicit context.
    stored_vrf = str(existing.get('vrf') or '').strip().casefold()
    existing_vrf_key = (
        ('explicit_global', '')
        if stored_vrf == 'global'
        else _canonical_endpoint_vrf_key(
            conn, existing_tenant_id, _endpoint_vrf_key(existing),
        )
    )
    incoming_vrf_key = _canonical_endpoint_vrf_key(
        conn, incoming_tenant_id, _endpoint_vrf_key(incoming),
    )

    if existing_site_id and incoming_site_id and existing_site_id != incoming_site_id:
        return 'conflict'
    if existing_tenant_id and incoming_tenant_id and existing_tenant_id != incoming_tenant_id:
        return 'conflict'
    if existing_vrf_key is not None and incoming_vrf_key is not None and existing_vrf_key != incoming_vrf_key:
        return 'conflict'

    if (
        existing_site_id and incoming_site_id
        and existing_tenant_id and incoming_tenant_id
        and existing_vrf_key is not None and incoming_vrf_key is not None
        and existing_site_id == incoming_site_id
        and existing_tenant_id == incoming_tenant_id
        and existing_vrf_key == incoming_vrf_key
    ):
        return 'same'
    return 'unknown'


def _classify_endpoint_port(
    interface_row: dict[str, Any] | None,
    *,
    is_topology_link: bool = False,
) -> str:
    """Require positive interface evidence before calling a MAC port access."""
    if not interface_row:
        return 'unknown'
    if (
        is_topology_link
        or _trace_interface_is_aggregation(interface_row)
        or str(interface_row.get('switchport_mode') or '').strip().lower()
        in {'trunk', 'tagged', 'hybrid'}
    ):
        return 'uplink'
    if _trace_access_evidence(interface_row):
        return 'access'
    return 'unknown'


def endpoint_access_port_evidence(conn, source_device_id: str, interface_name: str) -> str:
    """Read-only proof that a device/interface is an edge port.

    Returns ``access`` only for an explicitly access/untagged CMDB interface
    with no topology-uplink, bundle, or trunk evidence.  ``unknown`` is a
    fail-closed result for absent device/interface metadata.
    """
    device_id = str(source_device_id or '').strip()
    raw_name = str(interface_name or '').strip()
    normalized_name = normalize_interface_name(raw_name).strip().lower()
    if not device_id or not normalized_name:
        return 'unknown'

    topology_rows = conn.execute(
        """SELECT source_port AS interface_name FROM topology_links WHERE source_device_id = ?
           UNION ALL
           SELECT target_port AS interface_name FROM topology_links WHERE target_device_id = ?""",
        (device_id, device_id),
    ).fetchall()
    is_topology_link = any(
        normalize_interface_name(str(row['interface_name'] or '')).strip().lower() == normalized_name
        for row in topology_rows
    )
    identity = _load_trace_port_identity(conn, device_id, raw_name)
    if not identity.get('has_interface_record'):
        return 'uplink' if is_topology_link else 'unknown'
    if is_topology_link or identity.get('is_aggregation') or identity.get('is_trunk'):
        return 'uplink'
    return 'access' if _trace_identity_confirms_access_terminal(identity) else 'unknown'


def _set_cached_endpoint(
    ip: str, mac: str, device_id: str, port: str,
    vlan: str = '', site: str = '', confidence: str = '95%',
    hostname: str = '', vendor: str = '', os_type: str = '',
    asset_type: str = 'host', vrf: str = '', source_type: str = 'arp',
    first_seen: str = None
):
    """保存或更新终端事实记录到 network_endpoints 表。"""
    import uuid
    last_seen = _beijing_now_iso()
    if not first_seen:
        first_seen = last_seen
    uid = f"{ip}_{mac}"
    try:
        conn = get_db_connection()
        try:
            canonical_site_id = _resolve_endpoint_site_id(conn, device_id, site)
            device_context = _load_endpoint_device_contexts(
                conn, {str(device_id or '').strip()} if str(device_id or '').strip() else set(),
            ).get(str(device_id or '').strip(), {})
            site_row = conn.execute(
                'SELECT tenant_id FROM sites WHERE id = ?', (canonical_site_id,),
            ).fetchone() if canonical_site_id else None
            tenant_id = str(
                device_context.get('tenant_id')
                or (site_row['tenant_id'] if site_row else '')
                or DEFAULT_TENANT_ID
            )
            vrf_context_status, normalized_vrf = _explicit_vrf_context({'vrf': vrf})
            stored_vrf = 'global' if vrf_context_status == 'explicit_global' else normalized_vrf
            incoming_scope = {
                'tenant_id': tenant_id,
                'site': canonical_site_id,
                'vrf': stored_vrf,
                'vrf_context_status': vrf_context_status,
            }
            existing = conn.execute(
                """SELECT first_seen, switch_id, switch_port, vlan, vrf, site, is_active
                     FROM network_endpoints WHERE ip = ?""",
                (ip,),
            ).fetchone()
            if existing:
                relation = _endpoint_scope_relation(conn, dict(existing), incoming_scope)
                if relation != 'same':
                    logger.info(
                        "[IPLocator] Skipping endpoint cache update for %s because scope is %s",
                        ip, relation,
                    )
                    return
                first_seen = existing['first_seen']
                old_sw = existing['switch_id']
                old_port = existing['switch_port']
                old_vl = existing['vlan']
                if old_sw != device_id or old_port != port or old_vl != vlan:
                    drift_id = str(uuid.uuid4())
                    conn.execute(
                        '''INSERT INTO endpoint_history (id, ip, mac, old_switch_id, old_switch_port, old_vlan, new_switch_id, new_switch_port, new_vlan, drift_type, detected_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'drift', ?)''',
                        (drift_id, ip, mac, old_sw, old_port, old_vl, device_id, port, vlan, last_seen)
                    )

            conn.execute(
                '''INSERT INTO network_endpoints (id, ip, mac, hostname, vendor, os_type, asset_type, switch_id, switch_port, vlan, vrf, site, source_type, confidence, first_seen, last_seen, is_active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                   ON CONFLICT(ip) DO UPDATE SET
                       mac = excluded.mac,
                       hostname = excluded.hostname,
                       vendor = excluded.vendor,
                       os_type = excluded.os_type,
                       asset_type = excluded.asset_type,
                       switch_id = excluded.switch_id,
                       switch_port = excluded.switch_port,
                       vlan = excluded.vlan,
                       vrf = excluded.vrf,
                       site = excluded.site,
                       source_type = excluded.source_type,
                       confidence = excluded.confidence,
                       last_seen = excluded.last_seen,
                       is_active = 1
                   WHERE COALESCE(network_endpoints.site, '') <> ''
                     AND network_endpoints.site = excluded.site
                     AND COALESCE(network_endpoints.vrf, '') <> ''
                     AND network_endpoints.vrf = excluded.vrf''',
                (uid, ip, mac, hostname, vendor or lookup_vendor(mac), os_type, asset_type, device_id, port, vlan, stored_vrf, canonical_site_id, source_type, confidence, first_seen, last_seen),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception as exc:
        logger.error(f"[IPLocator] write endpoint cache DB error: {exc}")




# ── 全量 MAC 表采集 ─────────────────────────────────────────

def _normalize_mac_table_snapshot(
    records: list[dict],
    device_info: dict,
    *,
    context: dict[str, Any] | None = None,
    allow_empty: bool = False,
) -> list[dict] | None:
    """Normalize a complete MAC/FDB result; reject the whole snapshot on partial rows."""
    normalized_records = []
    device_id = str(device_info.get('id') or '')
    device_name = device_info.get('hostname') or device_info.get('ip_address')
    if not device_id:
        return None
    if not records:
        return [] if allow_empty else None
    for record in records:
        if not isinstance(record, dict):
            return None
        mac = re.sub(r'[^0-9a-f]', '', str(_record_value(record, 'mac', 'mac_address') or '').lower())
        port = str(_record_value(record, 'port', 'interface', 'destination_port') or '').strip()
        if len(mac) != 12 or not port:
            return None
        vrf_context_status, vrf_value = _explicit_vrf_context(record)
        normalized = {
            'mac': mac,
            'vlan': str(_record_value(record, 'vlan', 'vlan_id') or '').strip(),
            'port': port,
            'type': str(_record_value(record, 'type', 'entry_type') or '').strip(),
            'switch_id': device_id,
            'switch_name': device_name,
            'vrf_context_status': vrf_context_status,
            'vrf': vrf_value,
        }
        if context is not None:
            raw_key, raw_name = _raw_arp_local_context(record, context)
            context_type = str(context.get('context_type') or 'unknown').strip().lower()
            if context_type not in {'vrf', 'global'}:
                context_type = 'unknown'
            normalized.update({
                'context_source': str(context.get('context_source') or 'cli').strip().lower(),
                'context_type': context_type,
                'local_context_key': (
                    str(context.get('local_context_key') or '').strip()
                    if context_type in {'vrf', 'global'} else raw_key
                ),
                'local_context_name': (
                    str(context.get('local_context_name') or '').strip()
                    if context_type in {'vrf', 'global'} else raw_name
                ),
            })
        normalized_records.append(normalized)
    return normalized_records


def _load_scheduled_snmp_fdb_contexts(
    device_id: str,
    *,
    is_v3: bool,
    profile_context_name: str = '',
) -> tuple[list[dict[str, Any]], bool]:
    """Build exact SNMP context requests and report keys unavailable to this protocol."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """SELECT context_type, local_context_key, local_context_name
                 FROM ipam_device_routing_contexts
                WHERE device_id = ? AND context_source = 'snmp' AND status = 'active'
                ORDER BY local_context_key, context_type""",
            (device_id,),
        ).fetchall()
    finally:
        conn.close()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row['local_context_key'] or '').strip()
        grouped.setdefault(key, []).append(dict(row))

    if not is_v3:
        context = {
            'context_source': 'snmp', 'context_type': 'unknown',
            'local_context_key': '', 'local_context_name': '',
            'request_context_name': '', 'mapping_count': 0,
            'mapped_unique': False,
        }
        return [context], bool(grouped)

    contexts: list[dict[str, Any]] = []
    for key, candidates in sorted(grouped.items()):
        uniquely_mapped = len(candidates) == 1
        mapping_type = str(candidates[0].get('context_type') or '').strip().lower() if uniquely_mapped else ''
        typed = mapping_type in {'vrf', 'global'} and bool(key)
        contexts.append({
            'context_source': 'snmp',
            'context_type': mapping_type if typed else 'unknown',
            'local_context_key': key,
            'local_context_name': str(candidates[0].get('local_context_name') or '').strip() if typed else '',
            'request_context_name': key,
            'mapping_count': len(candidates),
            'mapped_unique': bool(typed and uniquely_mapped),
        })
    configured_context = str(profile_context_name or '').strip()
    if configured_context and configured_context not in grouped:
        contexts.append({
            'context_source': 'snmp', 'context_type': 'unknown',
            'local_context_key': configured_context, 'local_context_name': '',
            'request_context_name': configured_context, 'mapping_count': 0,
            'mapped_unique': False,
        })
    if not contexts:
        contexts.append({
            'context_source': 'snmp', 'context_type': 'unknown',
            'local_context_key': configured_context, 'local_context_name': '',
            'request_context_name': configured_context, 'mapping_count': 0,
            'mapped_unique': False,
        })
    return contexts, False


def _begin_current_fdb_context(
    *, device_id: str, context: dict[str, Any], attempted_at: str, run_id: str,
) -> int:
    from services.ipam_current_fdb_observation_service import begin_current_fdb_collection

    conn = get_db_connection()
    try:
        generation = begin_current_fdb_collection(
            conn,
            device_id=device_id,
            context_source=str(context['context_source']),
            context_type=str(context['context_type']),
            local_context_key=str(context['local_context_key']),
            attempted_at=attempted_at,
            run_id=run_id,
        )
        conn.commit()
        return generation
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_current_fdb_context(
    *, device_id: str, context: dict[str, Any], generation: int, status: str,
    attempted_at: str, completed_at: str, run_id: str,
    observations: list[dict[str, Any]] | None = None, error_code: str = '',
) -> int:
    from services.ipam_current_fdb_observation_service import finish_current_fdb_collection

    conn = get_db_connection()
    try:
        count = finish_current_fdb_collection(
            conn,
            device_id=device_id,
            context_source=str(context['context_source']),
            context_type=str(context['context_type']),
            local_context_key=str(context['local_context_key']),
            generation=generation,
            status=status,
            attempted_at=attempted_at,
            completed_at=completed_at,
            observations=observations,
            run_id=run_id,
            error_code=error_code,
        )
        conn.commit()
        return count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _collect_full_mac_table_from_device(device_info: dict, *, snmp_only: bool = False) -> dict[str, Any]:
    """Collect FDB facts and persist each verified transport/context generation."""
    device_id = str(device_info.get('id') or '').strip()
    device_label = device_info.get('hostname') or device_info.get('ip_address')
    run_id = uuid.uuid4().hex
    if not device_id:
        return {'success': False, 'current_state_success': False, 'records': [], 'transport': 'snmp',
                'error': 'FDB collection requires a device id', 'failure_class': 'unsupported'}

    try:
        from services.vault_service import resolve_collector_credentials
        from services.snmp_service import collect_bridge_mac_table

        resolved = resolve_collector_credentials(device_info)
        snmp_profile = (resolved.get('snmp') or {}) if is_snmp_collection_enabled(device_info) else {}
    except Exception as exc:
        snmp_profile = {}
        credential_error = exc
    else:
        credential_error = None

    snmp_failure: dict[str, Any] | None = None
    snmp_records: list[dict[str, Any]] = []
    snmp_interface_data = None
    snmp_interface_error = ''
    snmp_current_success = False
    snmp_legacy_safe = False
    snmp_coverage_partial = False
    snmp_has_active_mappings = False

    if snmp_only and (device_info.get('_snmp_not_configured') or not snmp_profile.get('configured')):
        reason = 'SNMP credentials are not configured'
        context = {
            'context_source': 'snmp', 'context_type': 'unknown',
            'local_context_key': '', 'local_context_name': '',
        }
        attempted_at = _beijing_now_iso()
        try:
            generation = _begin_current_fdb_context(
                device_id=device_id, context=context, attempted_at=attempted_at, run_id=run_id,
            )
            _finish_current_fdb_context(
                device_id=device_id, context=context, generation=generation, status='unsupported',
                attempted_at=attempted_at, completed_at=_beijing_now_iso(), run_id=run_id,
                error_code='unsupported',
            )
        except Exception as persist_exc:
            logger.warning('[FDB Sweep] Could not record unsupported SNMP state for %s (%s)', device_label, type(persist_exc).__name__)
        return {
            'success': False, 'current_state_success': False, 'legacy_replace_safe': False,
            'records': [], 'transport': 'snmp', 'error': reason, 'failure_class': 'unsupported',
            'coverage_status': 'unsupported', 'run_id': run_id,
        }

    if snmp_profile.get('configured'):
        version = str(snmp_profile.get('version') or '2c').strip().casefold()
        is_v3 = version in {'3', 'v3', 'snmpv3'}
        profile_context_name = str(snmp_profile.get('context_name') or '').strip() if is_v3 else ''
        contexts, unmapped_active_contexts = _load_scheduled_snmp_fdb_contexts(
            device_id, is_v3=is_v3, profile_context_name=profile_context_name,
        )
        snmp_has_active_mappings = any(int(context.get('mapping_count') or 0) > 0 for context in contexts) or unmapped_active_contexts
        target_ip = str(snmp_profile.get('server') or device_info.get('ip_address') or '').strip()
        profile_valid = bool(target_ip and (is_v3 or snmp_profile.get('community')))
        successful_context_count = 0
        failed_contexts: list[dict[str, Any]] = []

        for context in contexts:
            attempted_at = _beijing_now_iso()
            generation: int | None = None
            try:
                generation = _begin_current_fdb_context(
                    device_id=device_id, context=context, attempted_at=attempted_at, run_id=run_id,
                )
                if not profile_valid:
                    raise RuntimeError('SNMP FDB credentials or target are not configured')
                query_profile: str | dict[str, Any]
                if is_v3:
                    query_profile = dict(snmp_profile)
                    query_profile['context_name'] = str(context.get('request_context_name') or '')
                else:
                    query_profile = str(snmp_profile.get('community') or '')
                raw_records = asyncio.run(collect_bridge_mac_table(
                    target_ip, query_profile, port=int(snmp_profile.get('port') or 161), version=version,
                ))
                normalized = _normalize_mac_table_snapshot(
                    raw_records, device_info, context=context, allow_empty=True,
                )
                if normalized is None or len(normalized) != len(raw_records):
                    raise RuntimeError('SNMP bridge table returned incomplete or unusable MAC records')
                collection_status = 'complete' if context['context_type'] in {'vrf', 'global'} else 'scope_unknown'
                _finish_current_fdb_context(
                    device_id=device_id, context=context, generation=generation, status=collection_status,
                    attempted_at=attempted_at, completed_at=_beijing_now_iso(), run_id=run_id,
                    observations=normalized,
                )
                successful_context_count += 1
                snmp_records.extend(normalized)
            except Exception as exc:
                failure_class = _classify_arp_failure(exc)
                if generation is not None:
                    try:
                        _finish_current_fdb_context(
                            device_id=device_id, context=context, generation=generation,
                            status='unsupported' if failure_class == 'unsupported' else 'failed',
                            attempted_at=attempted_at, completed_at=_beijing_now_iso(), run_id=run_id,
                            error_code=failure_class,
                        )
                    except Exception as persist_exc:
                        logger.warning('[FDB Sweep] Could not record SNMP context failure for %s (%s)', device_label, type(persist_exc).__name__)
                failed_contexts.append({
                    **context, 'failure_class': failure_class,
                    'failure_detail': f"{type(exc).__name__}: {str(exc)[:180]}",
                })
                logger.info('SNMP MAC/FDB collection for %s failed (%s)', device_label, type(exc).__name__)

        snmp_current_success = successful_context_count > 0
        snmp_coverage_partial = bool(failed_contexts or unmapped_active_contexts)
        all_contexts_succeeded = bool(contexts) and successful_context_count == len(contexts)
        has_unknown_context = any(str(context.get('context_type')) == 'unknown' for context in contexts)
        one_unambiguous_context = (
            len(contexts) == 1
            and not unmapped_active_contexts
            and (
                bool(contexts[0].get('mapped_unique'))
                or (
                    str(contexts[0].get('context_type')) == 'unknown'
                    and not str(contexts[0].get('local_context_key') or '').strip()
                    and int(contexts[0].get('mapping_count') or 0) == 0
                )
            )
        )
        snmp_legacy_safe = all_contexts_succeeded and one_unambiguous_context

        if snmp_only and all_contexts_succeeded and not snmp_coverage_partial and len(contexts) == 1:
            try:
                from services.snmp_service import collect_qbridge_interface_vlan_data
                community_or_profile = dict(snmp_profile) if is_v3 else str(snmp_profile.get('community') or '')
                if is_v3:
                    community_or_profile['context_name'] = str(contexts[0].get('request_context_name') or '')
                snmp_interface_data = asyncio.run(collect_qbridge_interface_vlan_data(
                    target_ip, community_or_profile,
                    port=int(snmp_profile.get('port') or 161), version=version,
                ))
            except Exception as exc:
                snmp_interface_error = str(exc)
                logger.warning('[FDB Sweep] Port attributes unavailable for %s (%s)', device_label, type(exc).__name__)

        if all_contexts_succeeded and not snmp_coverage_partial and snmp_legacy_safe:
            legacy_records = [
                {key: value for key, value in record.items() if key not in {
                    'context_source', 'context_type', 'local_context_key', 'local_context_name',
                }}
                for record in snmp_records
            ]
            return {
                'success': True, 'current_state_success': True, 'legacy_replace_safe': True,
                'records': legacy_records, 'transport': 'snmp', 'coverage_status': 'scope_unknown' if has_unknown_context else 'complete',
                'coverage_total': len(contexts), 'coverage_supported': successful_context_count,
                'interface_vlan_data': snmp_interface_data, 'interface_evidence_error': snmp_interface_error,
                'run_id': run_id,
            }
        if all_contexts_succeeded and not snmp_coverage_partial:
            # The current projection retains every exact context.  The legacy
            # mac_table cannot represent a multi-context union safely.
            return {
                'success': False, 'current_state_success': True, 'legacy_replace_safe': False,
                'records': [], 'transport': 'snmp', 'coverage_status': 'partial',
                'coverage_total': len(contexts), 'coverage_supported': successful_context_count,
                'error': 'FDB contexts are stored separately; legacy whole-device cache cannot represent this scope',
                'run_id': run_id,
            }
        snmp_failure = {
            'error': (
                'SNMP FDB collection is incomplete for one or more routing contexts'
                + (f" ({failed_contexts[0]['failure_detail']})" if failed_contexts else '')
            ),
            'failure_class': failed_contexts[0]['failure_class'] if failed_contexts else 'scope_unknown',
            'coverage_total': len(contexts) + (1 if unmapped_active_contexts else 0),
            'coverage_supported': successful_context_count,
        }
    elif credential_error is not None and snmp_only:
        snmp_failure = {'error': 'SNMP credentials could not be resolved', 'failure_class': 'unsupported'}
    elif snmp_only:
        snmp_failure = {'error': 'SNMP FDB collection is disabled or credentials are not configured', 'failure_class': 'unsupported'}

    if snmp_only:
        return {
            'success': False, 'current_state_success': snmp_current_success, 'legacy_replace_safe': False,
            'records': [], 'transport': 'snmp',
            'error': (snmp_failure or {}).get('error', 'SNMP FDB collection failed'),
            'failure_class': (snmp_failure or {}).get('failure_class', 'collection_failed'),
            'coverage_status': 'partial' if snmp_current_success else 'failed',
            'coverage_total': (snmp_failure or {}).get('coverage_total', 1),
            'coverage_supported': (snmp_failure or {}).get('coverage_supported', 0),
            'run_id': run_id,
        }

    # CLI has its own source state and generation.  A failed SNMP attempt above
    # remains visible in the SNMP state row and cannot overwrite CLI or vice versa.
    cli_context = {
        'context_source': 'cli', 'context_type': 'unknown',
        'local_context_key': '', 'local_context_name': '',
    }
    attempted_at = _beijing_now_iso()
    cli_generation: int | None = None
    try:
        cli_generation = _begin_current_fdb_context(
            device_id=device_id, context=cli_context, attempted_at=attempted_at, run_id=run_id,
        )
        records: list[dict[str, Any]]
        if device_info.get('platform_profile_id'):
            from services.platform_registry_service import execute_platform_action
            cli_result = execute_platform_action(
                device_id, 'get_mac_table', user={
                    'id': f'ip-locator:{device_id}', 'username': 'ip-locator',
                    'role': 'Operator', 'tenant_id': device_info.get('tenant_id') or '',
                },
            )
            records = cli_result.get('records') or []
            if not cli_result.get('success') or str(cli_result.get('parse_status') or '').strip().lower() != 'matched':
                raise RuntimeError(str(cli_result.get('error') or 'MAC CLI/TextFSM result was empty or incomplete'))
        else:
            platform = str(device_info.get('platform') or 'cisco_ios').lower()
            if platform in ('huawei_vrp', 'h3c_comware'):
                command = 'display mac-address'
            elif platform == 'juniper_junos':
                command = 'show ethernet-switching table'
            else:
                command = 'show mac address-table'
            output = _send_command(device_info, command)
            records = []
            for line in output.splitlines():
                parsed = _parse_mac_table_line(line)
                if not parsed:
                    continue
                records.append({
                    'mac': parsed['mac'], 'vlan': str(parsed['vlan']).strip(),
                    'port': str(parsed['port']).strip(), 'type': parsed['type'],
                    'switch_id': device_id,
                    'switch_name': device_info.get('hostname') or device_info.get('ip_address') or '',
                })
        normalized = _normalize_mac_table_snapshot(records, device_info, context=cli_context)
        if normalized is None or len(normalized) != len(records):
            raise RuntimeError('MAC CLI output produced no complete, parseable snapshot')

        groups: dict[str, list[dict[str, Any]]] = {}
        for item in normalized:
            groups.setdefault(str(item.get('local_context_key') or '').strip(), []).append(item)
        conn = get_db_connection()
        try:
            active_cli_contexts = conn.execute(
                """SELECT local_context_key FROM ipam_device_routing_contexts
                    WHERE device_id = ? AND context_source = 'cli' AND status = 'active'""",
                (device_id,),
            ).fetchall()
        finally:
            conn.close()
        active_cli_keys = {str(row['local_context_key'] or '').strip() for row in active_cli_contexts}
        if set(groups) == {''}:
            _finish_current_fdb_context(
                device_id=device_id, context=cli_context, generation=cli_generation,
                status='scope_unknown', attempted_at=attempted_at, completed_at=_beijing_now_iso(),
                run_id=run_id, observations=normalized,
            )
        else:
            # The command-level reservation fences the device I/O.  Once a
            # parser reports raw keys, this result cannot safely be published
            # under a generation reserved after the I/O. Keep the reserved
            # attempt partial and leave any previously successful keyed state
            # untouched; the next run can only publish a key it reserved first.
            _finish_current_fdb_context(
                device_id=device_id, context=cli_context, generation=cli_generation,
                status='partial', attempted_at=attempted_at, completed_at=_beijing_now_iso(),
                run_id=run_id, error_code='raw_context_key_reported',
            )

        cli_scope_partial = bool(active_cli_keys) or set(groups) != {''} or snmp_has_active_mappings
        cli_legacy_safe = not cli_scope_partial and set(groups) == {''} and not active_cli_keys
        legacy_records = [
            {key: value for key, value in record.items() if key not in {
                'context_source', 'context_type', 'local_context_key', 'local_context_name',
            }}
            for record in normalized
        ]
        return {
            'success': not cli_scope_partial,
            'current_state_success': not cli_scope_partial,
            'legacy_replace_safe': cli_legacy_safe,
            'records': legacy_records if cli_legacy_safe else [],
            'transport': 'ssh', 'coverage_status': 'partial' if cli_scope_partial else 'scope_unknown',
            'coverage_total': max(1, len(active_cli_keys)), 'coverage_supported': 1,
            'interface_vlan_data': None, 'run_id': run_id,
            'error': ('CLI FDB coverage is partial or context-unknown' if cli_scope_partial else ''),
            'failure_class': 'scope_unknown' if cli_scope_partial else '',
        }
    except Exception as exc:
        failure_class = _classify_arp_failure(exc)
        if cli_generation is not None:
            try:
                _finish_current_fdb_context(
                    device_id=device_id, context=cli_context, generation=cli_generation,
                    status='unsupported' if failure_class == 'unsupported' else 'failed',
                    attempted_at=attempted_at, completed_at=_beijing_now_iso(), run_id=run_id,
                    error_code=failure_class,
                )
            except Exception as persist_exc:
                logger.warning('[FDB Sweep] Could not record CLI context failure for %s (%s)', device_label, type(persist_exc).__name__)
        logger.info('CLI MAC/FDB collection for %s failed (%s)', device_label, type(exc).__name__)
        return {
            'success': False, 'current_state_success': False, 'legacy_replace_safe': False,
            'records': [], 'transport': 'ssh', 'error': str(exc), 'failure_class': failure_class,
            'coverage_status': 'partial' if snmp_current_success else 'failed',
            'coverage_total': (snmp_failure or {}).get('coverage_total', 1),
            'coverage_supported': (snmp_failure or {}).get('coverage_supported', 0),
            'run_id': run_id,
        }


def _mac_snapshot_insert_batches(records, batch_size: int = 500):
    """Bound SQL size; repeated conflict keys must execute in input order."""
    batch = []
    keys = set()
    for record in records:
        key = record[0]
        if len(batch) == batch_size or key in keys:
            yield batch
            batch, keys = [], set()
        batch.append(record)
        keys.add(key)
    if batch:
        yield batch


def _persist_mac_table_records(device_snapshots: list[dict]) -> int:
    """Replace only devices with complete MAC snapshots; retain last-known rows on failures."""
    if not device_snapshots:
        return 0

    last_updated = _beijing_now_iso()
    persisted = 0
    conn = get_db_connection()
    try:
        complete_snapshots = []
        for snapshot in device_snapshots:
            if not snapshot.get('success') or snapshot.get('legacy_replace_safe') is False:
                continue
            records = snapshot.get('records') or []
            device_id = str(snapshot.get('device_id') or (records[0].get('switch_id') if records else '') or '').strip()
            if not device_id:
                continue
            prepared = []
            for record in records:
                mac = _normalize_mac(str(record.get('mac') or record.get('mac_address') or ''))
                interface_name = str(record.get('port') or record.get('interface') or '').strip()
                vlan_text = str(record.get('vlan') or record.get('vlan_id') or '').strip()
                if str(record.get('switch_id') or device_id).strip() != device_id or not mac or not interface_name:
                    prepared = []
                    break
                prepared.append((
                    f'{device_id}_{mac}_{interface_name}_{vlan_text}',
                    device_id,
                    mac,
                    interface_name,
                    int(vlan_text) if vlan_text.isdigit() else None,
                    str(record.get('type') or record.get('entry_type') or '').strip(),
                ))
            if not records or (prepared and len(prepared) == len(records)):
                complete_snapshots.append((device_id, prepared))

        for device_id, records in complete_snapshots:
            conn.execute('DELETE FROM mac_table WHERE device_id = ?', (device_id,))
            for batch in _mac_snapshot_insert_batches(records):
                values = ', '.join(['(?, ?, ?, ?, ?, ?, ?)'] * len(batch))
                conn.execute(
                    f'''INSERT INTO mac_table
                       (id, device_id, mac_address, interface_name, vlan_id, entry_type, last_updated)
                       VALUES {values}
                       ON CONFLICT(id) DO UPDATE SET
                           interface_name = excluded.interface_name,
                           vlan_id = excluded.vlan_id,
                           entry_type = excluded.entry_type,
                           last_updated = excluded.last_updated''',
                    tuple(value for record in batch for value in (*record, last_updated)),
                )
                persisted += len(batch)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return persisted


def get_network_endpoints() -> dict[str, Any]:
    """查询 network_endpoints 表所有活跃终端，供前端展示。"""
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
                "WHERE ne.is_active = 1 ORDER BY ne.last_seen DESC"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = []
    stats = {}
    for row in rows:
        e = dict(row)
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
        'columns': ['ip', 'mac', 'hostname', 'vendor', 'os_type', 'asset_type', 'switch_id', 'switch_port', 'vlan', 'vrf', 'site', 'source_type', 'confidence', 'first_seen', 'last_seen'],
        'timestamp': _beijing_now_iso(),
    }


async def get_network_endpoints_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_network_endpoints)


def get_ip_inventory() -> dict[str, Any]:
    """查询 ip_inventory 表所有 IP 资产，供前端展示。"""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT inv.ip, inv.mask, inv.device_id, inv.interface, inv.type, inv.last_seen, "
                "d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM ip_inventory inv LEFT JOIN devices d ON inv.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                'ORDER BY inv.last_seen DESC'
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = [dict(row) for row in rows]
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
        'columns': ['ip', 'mask', 'device_id', 'device_name', 'interface', 'type', 'last_seen'],
        'timestamp': _beijing_now_iso(),
    }


async def get_ip_inventory_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_ip_inventory)


def get_route_cache() -> dict[str, Any]:
    """查询 route_table 表所有路由条目，供前端展示。"""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT rc.id, rc.device_id, rc.vrf_name, rc.destination, rc.next_hop, rc.protocol, "
                "rc.outgoing_interface, rc.metric, rc.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM route_table rc LEFT JOIN devices d ON rc.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                'ORDER BY rc.device_id, rc.destination'
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = []
    for row in rows:
        row_dict = dict(row)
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

    proto_stats = {}
    for e in entries:
        p = e.get('protocol', 'unknown')
        proto_stats[p] = proto_stats.get(p, 0) + 1
    device_stats = {}
    site_stats = {}
    for e in entries:
        dn = e.get('device_name') or e.get('device_id', 'unknown')
        device_stats[dn] = device_stats.get(dn, 0) + 1
        site = e.get('site_name') or '未分配站点'
        site_stats[site] = site_stats.get(site, 0) + 1

    return {
        'total': len(entries),
        'protocol_stats': proto_stats,
        'device_stats': device_stats,
        'site_stats': site_stats,
        'entries': entries,
        'table_name': 'route_table',
        'columns': ['id', 'device_id', 'device_name', 'vrf_name', 'prefix', 'mask', 'next_hop', 'protocol', 'interface', 'metric', 'last_update'],
        'timestamp': _beijing_now_iso(),
    }


async def get_route_cache_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_route_cache)


def get_routing_neighbors() -> dict[str, Any]:
    """查询 routing_neighbors 表所有路由协议邻居条目，供前端展示。"""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT rn.id, rn.device_id, rn.protocol, rn.neighbor_id, rn.neighbor_ip, "
                "rn.local_interface, rn.state, rn.uptime, rn.local_as, rn.remote_as, rn.area_id, "
                "rn.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM routing_neighbors rn LEFT JOIN devices d ON rn.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                'ORDER BY rn.device_id, rn.protocol, rn.neighbor_ip'
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = []
    for row in rows:
        row_dict = dict(row)
        entries.append({
            'id': row_dict.get('id'),
            'device_id': row_dict.get('device_id'),
            'device_name': row_dict.get('device_name'),
            'site_name': row_dict.get('site_name') or '未分配站点',
            'protocol': row_dict.get('protocol'),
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

    proto_stats = {}
    for e in entries:
        p = e.get('protocol', 'unknown')
        proto_stats[p] = proto_stats.get(p, 0) + 1
    device_stats = {}
    site_stats = {}
    for e in entries:
        dn = e.get('device_name') or e.get('device_id', 'unknown')
        device_stats[dn] = device_stats.get(dn, 0) + 1
        site = e.get('site_name') or '未分配站点'
        site_stats[site] = site_stats.get(site, 0) + 1

    return {
        'total': len(entries),
        'protocol_stats': proto_stats,
        'device_stats': device_stats,
        'site_stats': site_stats,
        'entries': entries,
        'table_name': 'routing_neighbors',
        'columns': ['id', 'device_id', 'device_name', 'protocol', 'neighbor_id', 'neighbor_ip', 'local_interface', 'state', 'uptime', 'remote_as', 'area_id', 'last_update'],
        'timestamp': _beijing_now_iso(),
    }


def get_bgp_routes() -> dict[str, Any]:
    """查询 bgp_route_table 表所有路由条目，供前端展示。"""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT br.id, br.device_id, br.vrf_name, br.prefix, br.next_hop, br.metric, "
                "br.loc_pref, br.weight, br.as_path, br.local_as, br.is_best, br.is_active, "
                "br.last_updated, d.hostname AS device_name, "
                "COALESCE(s.site_name, s.site_code, NULLIF(d.site, ''), '未分配站点') AS site_name "
                "FROM bgp_route_table br LEFT JOIN devices d ON br.device_id = d.id "
                "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')) "
                'ORDER BY br.device_id, br.vrf_name, br.prefix, br.next_hop'
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []

    entries = []
    for row in rows:
        row_dict = dict(row)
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

    device_stats = {}
    site_stats = {}
    for e in entries:
        dn = e.get('device_name') or e.get('device_id', 'unknown')
        device_stats[dn] = device_stats.get(dn, 0) + 1
        site = e.get('site_name') or '未分配站点'
        site_stats[site] = site_stats.get(site, 0) + 1

    return {
        'total': len(entries),
        'device_stats': device_stats,
        'site_stats': site_stats,
        'entries': entries,
        'table_name': 'bgp_route_table',
        'columns': ['id', 'device_id', 'device_name', 'vrf_name', 'prefix', 'next_hop', 'metric', 'loc_pref', 'weight', 'as_path', 'local_as', 'is_best', 'is_active', 'last_update'],
        'timestamp': _beijing_now_iso(),
    }


async def get_routing_neighbors_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_routing_neighbors)


async def get_bgp_routes_async() -> dict[str, Any]:
    return await asyncio.to_thread(get_bgp_routes)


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

        records.append({
            'ip': ip,
            'mask': mask,
            'interface': intf_name,
            'device_id': dev_id,
            'device_name': dev_name,
        })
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
                
            records.append({
                'ip': ip,
                'mask': mask,
                'interface': current_intf,
                'device_id': dev_id,
                'device_name': dev_name,
            })
            
    return records


def _collect_device_interface_ips(device_info: dict) -> list[dict]:
    """先通过 IP-MIB 采集接口地址，缺少可用 SNMP 快照时再回退 CLI。"""
    platform = str(device_info.get('platform') or 'cisco_ios').lower()
    if platform in _ARP_UNSUPPORTED_PLATFORMS:
        return []

    try:
        from services.vault_service import resolve_collector_credentials
        from services.snmp_service import collect_interface_ip_addresses

        snmp_profile = (
            (resolve_collector_credentials(device_info).get('snmp') or {})
            if is_snmp_collection_enabled(device_info)
            else {}
        )
        if snmp_profile.get('configured'):
            version = str(snmp_profile.get('version') or '2c').strip().casefold()
            is_v3 = version in {'3', 'v3', 'snmpv3'}
            community_or_profile = dict(snmp_profile) if is_v3 else str(snmp_profile.get('community') or '')
            target_ip = str(snmp_profile.get('server') or device_info.get('ip_address') or '').strip()
            if target_ip and (is_v3 or community_or_profile):
                snmp_records = asyncio.run(
                    collect_interface_ip_addresses(
                        target_ip,
                        community_or_profile,
                        port=int(snmp_profile.get('port') or 161),
                        version=version,
                    )
                )
                ipv4_records = [
                    {
                        'ip': str(record.get('ip_address') or '').strip(),
                        'mask': _int_to_netmask(int(record.get('prefix_length'))),
                        'interface': str(record.get('interface') or '').strip(),
                        'device_id': device_info.get('id'),
                        'device_name': device_info.get('hostname') or device_info.get('ip_address'),
                    }
                    for record in snmp_records
                    if str(record.get('ip_version') or '').strip().lower() in {'4', 'ipv4'}
                    and record.get('ip_address')
                    and record.get('interface')
                    and str(record.get('prefix_length') or '').isdigit()
                ]
                if ipv4_records:
                    return ipv4_records
    except Exception as exc:
        logger.info(
            "SNMP interface address collection for %s failed (%s); falling back to CLI",
            device_info.get('hostname') or device_info.get('ip_address'),
            type(exc).__name__,
        )

    if device_info.get('platform_profile_id'):
        try:
            from services.platform_registry_service import execute_platform_action
            result = execute_platform_action(
                str(device_info['id']),
                'get_ip_interfaces',
                user={
                    'id': f"ip-locator:{device_info.get('id') or 'unknown'}",
                    'username': 'ip-locator',
                    'role': 'Operator',
                    'tenant_id': device_info.get('tenant_id') or '',
                },
            )
            return [
                {
                    'ip': str(record.get('ip_address') or record.get('ip') or '').strip(),
                    'mask': str(record.get('prefix_length') or record.get('mask') or '').strip(),
                    'interface': str(record.get('interface') or record.get('local_interface') or '').strip(),
                    'device_id': device_info.get('id'),
                    'device_name': device_info.get('hostname') or device_info.get('ip_address'),
                }
                for record in (result.get('records') or [] if result.get('success') else [])
                if str(record.get('ip_address') or record.get('ip') or '').strip()
            ]
        except Exception as exc:
            logger.debug("[IP Inventory] Registry interface collection failed: %s", exc)
            return []

    # Prefer detailed interface command that returns masks
    if platform in ('huawei_vrp', 'h3c_comware'):
        cmd = 'display ip interface'
    else:
        cmd = 'show ip interface'

    try:
        output = _send_command(device_info, cmd)
        records = _parse_detailed_interface_ips(output, platform, device_info)
        if records:
            return records
        # If no records parsed (perhaps command succeeded but output empty/unparsed), raise to fallback
        raise ValueError("No interface IP records parsed from detailed command.")
    except Exception as exc:
        logger.warning(
            "[IP Inventory] Detailed interface IP collection failed for %s (%s); falling back to brief",
            device_info.get('hostname') or device_info.get('ip_address'),
            type(exc).__name__,
        )
        if platform in ('huawei_vrp', 'h3c_comware'):
            cmd_fallback = 'display ip interface brief'
        else:
            cmd_fallback = 'show ip interface brief'
        try:
            output = _send_command(device_info, cmd_fallback)
            return _parse_brief_interface_ips(output, device_info)
        except Exception as fallback_exc:
            logger.warning(
                "[IP Inventory] Interface IP collection failed for %s (%s)",
                device_info.get('hostname') or device_info.get('ip_address'),
                type(fallback_exc).__name__,
            )
            return []


# ── IP Inventory 同步 ────────────────────────────────────

def _filter_prefix_projection_devices(
    device_rows: list[dict[str, Any]],
    device_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep only device snapshots whose effective policy allows IPAM projection."""
    return [
        dict(row) for row in device_rows
        if (device_ids is None or str(row.get('device_id') or row.get('id') or '') in device_ids)
        and should_collect(dict(row), 'prefix_projection')
    ]


def _sync_prefixes_from_current_interfaces(device_ids: set[str] | None = None) -> dict[str, int]:
    """Bridge inventory/full-sync results into automatic Prefix discovery."""
    try:
        conn = get_db_connection()
        try:
            device_rows = conn.execute(
                """
                SELECT DISTINCT i.device_id, d.role, d.platform, d.collection_policy_json
                FROM interfaces i
                JOIN devices d ON d.id = i.device_id
                WHERE COALESCE(i.primary_ip, '') <> ''
                   OR COALESCE(i.ip_address, '') <> ''
                ORDER BY i.device_id
                """
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("[Prefix Sync] Unable to load interface snapshots: %s", exc, exc_info=True)
        return {"devices": 0, "created": 0, "updated": 0, "failed": 0}

    device_rows = _filter_prefix_projection_devices([dict(row) for row in device_rows], device_ids)
    from services.prefix_discovery_service import discover_prefixes_from_interface_snapshot

    totals = {"devices": len(device_rows), "created": 0, "updated": 0, "failed": 0}
    run_id = f"ip-inventory-sync-{uuid.uuid4().hex[:12]}"
    for row in device_rows:
        device_id = str(row["device_id"] or "")
        if not device_id:
            continue
        try:
            result = discover_prefixes_from_interface_snapshot(device_id, collection_run_id=run_id)
            totals["created"] += int(result.get("created") or 0)
            totals["updated"] += int(result.get("updated") or 0)
        except Exception as exc:
            totals["failed"] += 1
            logger.warning("[Prefix Sync] Interface snapshot failed for %s: %s", device_id, exc, exc_info=True)
    logger.info(
        "[Prefix Sync] Synced interface snapshots: devices=%d created=%d updated=%d failed=%d",
        totals["devices"], totals["created"], totals["updated"], totals["failed"],
    )
    return totals


def _sync_ip_inventory_impl(*, collect_device_interfaces: bool = True):
    """从已登记的 IPAM (ip_addresses) 与设备接口配置中同步 Loopback/物理接口 IP 到 ip_inventory。"""
    logger.info("[IP Inventory Sync] Starting sync from ip_addresses and device interfaces...")
    total_ipam = 0
    total_device = 0

    # ── Phase 1: Sync from IPAM (ip_addresses) ──
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT ip.address, ip.device_id, ip.interface_name, d.hostname, ip.ip_address "
                "FROM ip_addresses ip "
                "JOIN devices d ON ip.device_id = d.id"
            ).fetchall()

            last_seen = _beijing_now_iso()
            for row in rows:
                ip = row['address'].strip()
                ip_addr_with_mask = row['ip_address'] or ''
                intf = row['interface_name'] or 'unknown'
                dev_id = row['device_id']

                # Compute mask based on registered ip_address (which contains prefix length)
                mask = '255.255.255.255'
                if '/' in ip_addr_with_mask:
                    try:
                        prefix_len = int(ip_addr_with_mask.split('/')[1])
                        mask = _int_to_netmask(prefix_len)
                    except Exception:
                        pass
                elif '/' in ip:
                    try:
                        prefix_len = int(ip.split('/')[1])
                        mask = _int_to_netmask(prefix_len)
                        ip = ip.split('/')[0]
                    except Exception:
                        pass

                intf_lower = intf.lower()
                ip_type = 'physical'
                if 'loopback' in intf_lower or 'lo' in intf_lower:
                    ip_type = 'loopback'
                elif 'vlan' in intf_lower or 'vl' in intf_lower:
                    ip_type = 'vlan'
                elif 'tunnel' in intf_lower:
                    ip_type = 'tunnel'

                conn.execute(
                    '''INSERT INTO ip_inventory (ip, mask, device_id, interface, vrf_name, type, last_seen)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (device_id, interface, vrf_name, ip) DO UPDATE SET
                           mask = excluded.mask,
                           type = excluded.type,
                           last_seen = excluded.last_seen''',
                    (ip, mask, str(dev_id or ''), str(intf or ''), 'default', ip_type, last_seen),
                )
                total_ipam += 1
            conn.commit()
            logger.info(f"[IP Inventory Sync] Phase 1 (IPAM): synced {total_ipam} IPs.")
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[IP Inventory Sync] Phase 1 (IPAM) failed: {e}")

    if not collect_device_interfaces:
        logger.info("[IP Inventory Sync] Skipping legacy device CLI collection; SNMP-first interface collector owns that domain.")
        return

    # ── Phase 2: Auto-discover interface IPs from online devices ──
    try:
        all_devices = _load_eligible_devices(allow_snmp_only=True)
        if all_devices:
            workers = min(5, len(all_devices))
            device_ips: list[dict] = []
            device_record_counts: dict[str, int] = {}
            with ThreadPoolExecutor(max_workers=workers) as executor:
                future_map = {
                    executor.submit(_collect_device_interface_ips, dev): dev
                    for dev in all_devices
                }
                for future in as_completed(future_map):
                    dev = future_map[future]
                    try:
                        records = future.result()
                        device_ips.extend(records)
                        device_record_counts[dev['id']] = len(records)
                    except Exception as exc:
                        device_record_counts[dev['id']] = 0
                        logger.warning(
                            "[IP Inventory Sync] Device collection failed for %s (%s)",
                            dev.get('hostname') or dev.get('ip_address'),
                            type(exc).__name__,
                        )

            if device_ips:
                conn = get_db_connection()
                try:
                    last_seen = _beijing_now_iso()
                    for rec in device_ips:
                        ip = rec['ip']
                        intf = rec['interface']
                        dev_id = rec['device_id']
                        mask = rec.get('mask', '255.255.255.255')

                        intf_lower = intf.lower()
                        ip_type = 'physical'
                        if 'loopback' in intf_lower or 'lo' in intf_lower:
                            ip_type = 'loopback'
                        elif 'vlan' in intf_lower or 'vl' in intf_lower:
                            ip_type = 'vlan'
                        elif 'tunnel' in intf_lower:
                            ip_type = 'tunnel'

                        vrf_name = str(rec.get('vrf_name') or 'default').strip() or 'default'
                        conn.execute(
                            '''INSERT INTO ip_inventory (ip, mask, device_id, interface, vrf_name, type, last_seen)
                               VALUES (?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT (device_id, interface, vrf_name, ip) DO UPDATE SET
                                   mask = excluded.mask,
                                   type = excluded.type,
                                   last_seen = excluded.last_seen''',
                            (ip, mask, str(dev_id or ''), str(intf or ''), vrf_name, ip_type, last_seen),
                        )
                        total_device += 1
                    conn.commit()
                    successful_devices = sum(1 for count in device_record_counts.values() if count > 0)
                    logger.info(
                        "[IP Inventory Sync] Phase 2 (Devices): synced %d IPs from %d/%d devices; no usable records from %s",
                        total_device,
                        successful_devices,
                        len(all_devices),
                        ', '.join(
                            dev.get('hostname') or dev.get('ip_address') or dev['id']
                            for dev in all_devices
                            if device_record_counts.get(dev['id'], 0) == 0
                        ) or 'none',
                    )
                finally:
                    conn.close()
    except Exception as e:
        logger.error(f"[IP Inventory Sync] Phase 2 (Devices) failed: {e}")

    logger.info(f"[IP Inventory Sync] Complete — IPAM: {total_ipam}, Devices: {total_device}")


# ── 终端事实库后台同步 ──────────────────────────────────

def sync_ip_inventory():
    """Sync IP inventory and immediately project current interfaces to Prefixes."""
    result = _sync_ip_inventory_impl()
    _sync_prefixes_from_current_interfaces()
    return result


def run_unified_nsot_sync(device_ids: list[str] | set[str] | None = None) -> dict[str, Any]:
    """Run the Network Reality refresh as one ordered, auditable workflow.

    Prefix projection deliberately runs after topology/interface collection so
    the final Prefix view uses the same interface snapshot that the CMDB page
    displays, including Loopback interfaces.
    """
    from services.scheduler_service import (
        sync_bgp_routes_job,
        sync_routing_neighbors_job,
        sync_topology_and_interfaces_job,
    )
    from services.interface_collection_service import collect_interface_status_for_online_devices

    target_device_ids = None if device_ids is None else {str(device_id) for device_id in device_ids if str(device_id)}
    topology_result: dict[str, Any] = {}
    interface_status_result: dict[str, Any] = {}
    prefix_result: dict[str, int] = {"devices": 0, "created": 0, "updated": 0, "failed": 0}
    try:
        run_endpoint_fact_collector(
            device_ids=target_device_ids,
        )
        run_route_collector(respect_collection_policy=True, device_ids=target_device_ids)
        sync_routing_neighbors_job(device_ids=target_device_ids)
        sync_bgp_routes_job(device_ids=target_device_ids)
        topology_result = sync_topology_and_interfaces_job(
            device_ids=target_device_ids,
            collect_interfaces=False,
        ) or {}
        interface_status_result = collect_interface_status_for_online_devices(target_device_ids=target_device_ids)
        if target_device_ids is None:
            # Preserve the legacy IPAM-registration projection into ip_inventory
            # without rerunning the old device CLI address collector. The new
            # interface collector already refreshed the device-derived snapshot.
            _sync_ip_inventory_impl(collect_device_interfaces=False)
    finally:
        # Even if an auxiliary collector fails, project the latest interface
        # snapshots only for devices whose effective template permits it.
        prefix_result = _sync_prefixes_from_current_interfaces(device_ids=target_device_ids)
    return {
        "topology": topology_result if isinstance(topology_result, dict) else {},
        "interface_status": interface_status_result,
        "prefixes": prefix_result,
    }


def _filter_endpoints_for_device_scope(
    endpoints: list[dict[str, Any]],
    device_ids: set[str] | None,
) -> list[dict[str, Any]]:
    """Keep endpoint writes owned by selected devices for a scoped run."""
    if device_ids is None:
        return endpoints
    return [
        endpoint for endpoint in endpoints
        if str(endpoint.get('device_id') or '') in device_ids
    ]


def _endpoint_mac_collection_enabled(device: dict[str, Any]) -> bool:
    """Keep scheduled FDB polling on switching roles unless explicitly enabled."""
    override = explicit_collector_override(device, 'mac_table')
    if override is False:
        return False
    if override is True:
        return True
    template = parse_collection_policy(device.get('collection_policy_json')).get('template')
    if template and template not in {'role_default', 'custom'}:
        return should_collect(device, 'mac_table')
    if should_collect(device, 'mac_table'):
        return True
    role_value = device.get('physical_asset_device_role') or device.get('role')
    return normalize_device_role(role_value) in _ENDPOINT_MAC_TABLE_ROLES


def run_endpoint_collector(
    *,
    refresh_arp: bool = True,
    device_ids: set[str] | None = None,
    sync_inventory: bool = True,
    snmp_only: bool = False,
):
    """
    后台终端事实库同步任务：
    1. 触发 ARP Sweep 以确保本地 ARP 缓存最新。
    2. 获取所有的在线交换机设备，并发采集其完整的 MAC 地址表。
    3. 获取所有的 LLDP 拓扑连接，构建上联口白名单。
    4. 对比 ARP 和 MAC，找出每个活跃 IP 的最佳接入端口，写入 network_endpoints 表。
    5. 同步 IP Inventory 表。
    """
    logger.info("[Endpoint Collector] Starting endpoint cache sync...")
    t0 = time.time()

    # 1. 确保 ARP 缓存最新
    if refresh_arp:
        try:
            run_arp_sweep(device_ids=device_ids)
            if snmp_only:
                project_endpoint_evidence()
        except Exception as e:
            logger.error(f"[Endpoint Collector] ARP sweep failed: {e}")

    arp_data = get_arp_table()
    arp_entries = arp_data.get('entries', [])
    if not arp_entries:
        logger.info("[Endpoint Collector] No active ARP entries found; continuing with eligible L2 MAC collection.")

    # 2. 获取所有在线交换机
    all_eligible = _load_eligible_devices(
        allow_snmp_only=True,
        include_snmp_unconfigured=snmp_only,
        include_snmp_table_platforms=snmp_only,
    )
    if device_ids is not None:
        all_eligible = [device for device in all_eligible if str(device.get('id') or '') in device_ids]
    retry_state: dict[str, dict[str, Any]] = {}
    if snmp_only:
        # The scheduled SNMP-only job must not probe every SNMP-capable asset.
        # Core/distribution/access switches remain included; other roles need
        # an explicit MAC-table opt-in or an enabled collection template.
        mac_scope_devices = [device for device in all_eligible if _endpoint_mac_collection_enabled(device)]
        retry_state = _load_mac_collection_state()
        now = datetime.now(timezone.utc)
        switch_devices = [
            device for device in mac_scope_devices
            if _arp_device_is_due(retry_state.get(str(device.get('id') or ''), {}), now)
        ]
    else:
        switch_devices = [d for d in filter_devices(all_eligible, "mac_table") if should_collect(d, "endpoint_location")]
        mac_scope_devices = switch_devices
    mac_scope_device_ids = {
        str(device.get('id') or '').strip()
        for device in mac_scope_devices
        if str(device.get('id') or '').strip()
    }
    if not switch_devices:
        logger.info("[Endpoint Collector] No eligible switch devices found.")
        if device_ids is None and sync_inventory:
            try:
                sync_ip_inventory()
            except Exception as e:
                logger.error(f"[Endpoint Collector] Error syncing IP Inventory: {e}")
        return

    workers = min(2 if snmp_only else 3, len(switch_devices))
    mac_device_snapshots: list[dict[str, Any]] = []
    all_mac_records: list[dict] = []
    mac_status_updates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {}
        for dev in switch_devices:
            future = (
                executor.submit(_collect_full_mac_table_from_device, dev, snmp_only=True)
                if snmp_only
                else executor.submit(_collect_full_mac_table_from_device, dev)
            )
            future_map[future] = dev
        for future in as_completed(future_map):
            dev = future_map[future]
            try:
                result = future.result()
                legacy_replace_safe = bool(result.get('legacy_replace_safe', True))
                snapshot_success = bool(result.get('success')) and legacy_replace_safe
                current_state_success = bool(result.get('current_state_success', result.get('success')))
                coverage_partial = (
                    str(result.get('coverage_status') or '').strip().lower() == 'partial'
                    or (bool(result.get('success')) and not legacy_replace_safe)
                )
                snapshot = {
                    'device_id': str(dev.get('id') or ''),
                    'success': snapshot_success,
                    'current_state_success': current_state_success,
                    'legacy_replace_safe': legacy_replace_safe,
                    'coverage_status': result.get('coverage_status') or ('complete' if snapshot_success else 'failed'),
                    'records': (result.get('records') or []) if snapshot_success else [],
                    'transport': result.get('transport') or 'ssh',
                    'error': result.get('error') or '',
                    'failure_class': result.get('failure_class') or '',
                    'coverage_total': int(result.get('coverage_total') or (len(result.get('records') or []) if snapshot_success else 0)),
                    'coverage_supported': int(result.get('coverage_supported') or (1 if snapshot_success else 0)),
                    'interface_vlan_data': result.get('interface_vlan_data'),
                    'interface_evidence_error': result.get('interface_evidence_error') or '',
                }
                mac_device_snapshots.append(snapshot)
                mac_status_updates.append({
                    'device_id': snapshot['device_id'],
                    'collector': 'mac_table',
                    'status': (
                        'success' if snapshot['success'] else
                        'partial' if current_state_success or coverage_partial else
                        ('unsupported' if snapshot['failure_class'] == 'unsupported' else 'failed')
                    ),
                    'transport': snapshot['transport'],
                    'source': 'endpoint_fact_sweep',
                    'coverage_total': snapshot['coverage_total'],
                    'coverage_supported': snapshot['coverage_supported'],
                    'error_code': snapshot['failure_class'] or ('' if snapshot['success'] else 'snmp_fdb_failed'),
                    'error_message': snapshot['error'],
                    'failure_class': snapshot['failure_class'] or ('' if snapshot['success'] else 'collection_failed'),
                    'next_retry_at': None if snapshot['success'] else (
                        datetime.now(timezone.utc) + timedelta(
                            seconds=_arp_retry_delay(
                                snapshot['failure_class'] or 'collection_failed',
                                int(retry_state.get(snapshot['device_id'], {}).get('consecutive_failures') or 0) + 1,
                            )
                        )
                    ).replace(microsecond=0).isoformat(),
                    'circuit_state': 'closed' if snapshot['success'] else 'backoff',
                })
                if snapshot['success']:
                    all_mac_records.extend(snapshot['records'])
                else:
                    logger.warning(
                        "[Endpoint Collector] Incomplete MAC snapshot from %s via %s: %s",
                        dev.get('hostname') or dev.get('ip_address'),
                        snapshot['transport'],
                        snapshot['error'] or 'no complete records',
                    )
            except Exception as exc:
                logger.debug(f"[Endpoint Collector] MAC collection error from {dev.get('ip_address')}: {exc}")
                mac_device_snapshots.append({
                    'device_id': str(dev.get('id') or ''),
                    'success': False,
                    'current_state_success': False,
                    'legacy_replace_safe': False,
                    'coverage_status': 'failed',
                    'records': [],
                    'transport': 'snmp' if snmp_only else 'ssh',
                    'error': str(exc),
                    'failure_class': _classify_arp_failure(exc),
                })
                mac_status_updates.append({
                    'device_id': str(dev.get('id') or ''),
                    'collector': 'mac_table',
                    'status': 'failed',
                    'transport': 'snmp' if snmp_only else 'ssh',
                    'source': 'endpoint_fact_sweep',
                    'coverage_total': 0,
                    'coverage_supported': 0,
                    'error_code': _classify_arp_failure(exc),
                    'error_message': str(exc),
                    'failure_class': _classify_arp_failure(exc),
                    'next_retry_at': (
                        datetime.now(timezone.utc) + timedelta(
                            seconds=_arp_retry_delay(
                                _classify_arp_failure(exc),
                                int(retry_state.get(str(dev.get('id') or ''), {}).get('consecutive_failures') or 0) + 1,
                            )
                        )
                    ).replace(microsecond=0).isoformat(),
                    'circuit_state': 'backoff',
                })

    record_collection_results(mac_status_updates)

    try:
        persisted_count = _persist_mac_table_records(mac_device_snapshots)
        logger.info("[Endpoint Collector] Replaced complete MAC snapshots with %d observations.", persisted_count)
    except Exception as exc:
        logger.error("[Endpoint Collector] Error writing MAC observations to mac_table: %s", exc)
        return

    for snapshot in mac_device_snapshots:
        data = snapshot.get('interface_vlan_data')
        if not snapshot.get('success'):
            continue
        if not data:
            if snapshot.get('interface_evidence_error'):
                record_collection_results([{
                    'device_id': snapshot['device_id'], 'collector': 'endpoint_port_attributes',
                    'status': 'failed', 'transport': 'snmp', 'source': 'endpoint_fact_sweep',
                    'error_code': 'port_attributes_unavailable',
                    'error_message': snapshot['interface_evidence_error'],
                }])
            continue
        try:
            from services.interface_collection_service import _upsert_qbridge_vlan_data
            counts = _upsert_qbridge_vlan_data(snapshot['device_id'], data)
            record_collection_results([{
                'device_id': snapshot['device_id'], 'collector': 'endpoint_port_attributes',
                'status': 'success', 'transport': 'snmp', 'source': 'endpoint_fact_sweep',
                'coverage_total': counts.get('interfaces', 0),
                'coverage_supported': counts.get('mode_inferred', 0),
                'metadata': {'interfaces': [
                    item.get('interface') for item in data.get('interfaces', [])
                    if not item.get('tagged_vlans')
                    and set(item.get('untagged_vlans') or []) == {item.get('pvid')}
                ]},
            }])
        except Exception as exc:
            logger.warning('[FDB Sweep] Could not persist port attributes for %s (%s)', snapshot['device_id'], type(exc).__name__)
            record_collection_results([{
                'device_id': snapshot['device_id'], 'collector': 'endpoint_port_attributes',
                'status': 'failed', 'transport': 'snmp', 'source': 'endpoint_fact_sweep',
                'error_code': 'port_attributes_persist_failed', 'error_message': type(exc).__name__,
                'metadata': {'interfaces': []},
            }])

    incomplete_devices = [snapshot for snapshot in mac_device_snapshots if not snapshot.get('success')]
    attempted_mac_device_ids = {
        str(snapshot.get('device_id') or '').strip()
        for snapshot in mac_device_snapshots
        if str(snapshot.get('device_id') or '').strip()
    }
    complete_mac_device_ids = {
        str(snapshot.get('device_id') or '').strip()
        for snapshot in mac_device_snapshots
        if snapshot.get('success') and str(snapshot.get('device_id') or '').strip()
    }
    mac_coverage_complete = (
        not incomplete_devices
        and attempted_mac_device_ids == mac_scope_device_ids
        and complete_mac_device_ids == mac_scope_device_ids
    )
    partial_mac_coverage = not mac_coverage_complete
    if partial_mac_coverage:
        logger.warning(
            "[Endpoint Collector] MAC coverage partial; updating %d/%d eligible devices and preserving locations outside complete snapshots.",
            len(complete_mac_device_ids), len(mac_scope_device_ids),
        )

    if not all_mac_records:
        logger.warning("[Endpoint Collector] No complete MAC observations were collected; preserving endpoint locations.")
        if device_ids is None and sync_inventory:
            try:
                sync_ip_inventory()
            except Exception as exc:
                logger.error("[Endpoint Collector] Error syncing IP Inventory after empty MAC collection: %s", exc)
        return

    # 3. 收集 LLDP、CMDB 站点/租户和接口证据。
    arp_source_device_ids = {
        str(item.get('device_id') or '').strip() for item in arp_entries
        if str(item.get('device_id') or '').strip()
    }
    mac_source_device_ids = {
        str(item.get('switch_id') or '').strip() for item in all_mac_records
        if str(item.get('switch_id') or '').strip()
    }
    endpoint_context_device_ids = (
        arp_source_device_ids
        | mac_source_device_ids
        | {str(device.get('id') or '').strip() for device in all_eligible if device.get('id')}
    )
    conn = get_db_connection()
    uplink_ports = set()
    interface_rows_by_port: dict[tuple[str, str], list[dict[str, Any]]] = {}
    device_contexts: dict[str, dict[str, Any]] = {}
    interface_ips_by_scope: dict[tuple[str, str, tuple[str, str]], set[str]] = {}
    interface_vrf_cache: dict[tuple[str, str], tuple[str, str] | None] = {}
    try:
        device_contexts = _load_endpoint_device_contexts(conn, endpoint_context_device_ids)
        rows = conn.execute("SELECT source_device_id, source_port, target_device_id, target_port FROM topology_links").fetchall()
        for r in rows:
            if r['source_device_id'] and r['source_port']:
                uplink_ports.add((r['source_device_id'], normalize_interface_name(r['source_port']).lower()))
            if r['target_device_id'] and r['target_port']:
                uplink_ports.add((r['target_device_id'], normalize_interface_name(r['target_port']).lower()))
        interface_rows = conn.execute(
            """SELECT device_id, interface_name, interface_type, switchport_mode,
                      access_vlan, primary_ip, ip_address, vrf_id
                 FROM interfaces"""
        ).fetchall()
        for row in interface_rows:
            device_id = str(row['device_id'] or '')
            port_key = (device_id, normalize_interface_name(row['interface_name']).lower())
            interface_rows_by_port.setdefault(port_key, []).append(dict(row))
            scope = device_contexts.get(device_id) or {}
            if not scope.get('scope_valid'):
                continue
            raw_interface_vrf = str(row['vrf_id'] or '').strip()
            interface_vrf_cache_key = (str(scope['tenant_id']), raw_interface_vrf)
            if not raw_interface_vrf:
                interface_vrf_key = ('explicit_global', '')
            else:
                if interface_vrf_cache_key not in interface_vrf_cache:
                    interface_vrf_cache[interface_vrf_cache_key] = _canonical_endpoint_vrf_key(
                        conn, str(scope['tenant_id']), ('explicit_vrf', raw_interface_vrf),
                    )
                interface_vrf_key = interface_vrf_cache[interface_vrf_cache_key]
            if interface_vrf_key is None:
                continue
            scope_key = (str(scope['tenant_id']), str(scope['site_id']), interface_vrf_key)
            for field in ('primary_ip', 'ip_address'):
                address = _canonical_endpoint_ip(row[field])
                if address:
                    interface_ips_by_scope.setdefault(scope_key, set()).add(address)
        for scope in device_contexts.values():
            if not scope.get('scope_valid') or not scope.get('device_ip'):
                continue
            # devices.ip_address is the management/default-table address. It
            # is not evidence that the same IP is owned in every VRF.
            scope_key = (str(scope['tenant_id']), str(scope['site_id']), ('explicit_global', ''))
            interface_ips_by_scope.setdefault(scope_key, set()).add(str(scope['device_ip']))
    except Exception as e:
        logger.debug(f"[Endpoint Collector] Error querying topology links: {e}")
        uplink_ports = set()
        interface_rows_by_port = {}
        device_contexts = {}
        interface_ips_by_scope = {}
    finally:
        conn.close()

    # L2 MAC rows usually have no VRF field. Use a VLAN mapping only as a
    # join key, and only when active IPAM VLAN-linked prefixes resolve it to
    # one canonical VRF. The source MAC record itself remains VRF-unknown.
    association_conn = get_db_connection()
    vlan_vrf_cache: dict[tuple[str, str, str], tuple[str, str] | None] = {}
    explicit_vrf_cache: dict[tuple[str, tuple[str, str]], tuple[str, str] | None] = {}

    def explicit_vrf_key(record: dict[str, Any], tenant_id: str) -> tuple[str, str] | None:
        source_key = _endpoint_vrf_key(record)
        if source_key is None or source_key[0] == 'explicit_global':
            return source_key
        cache_key = (tenant_id, source_key)
        if cache_key not in explicit_vrf_cache:
            explicit_vrf_cache[cache_key] = _canonical_endpoint_vrf_key(
                association_conn, tenant_id, source_key,
            )
        return explicit_vrf_cache[cache_key]

    def mac_association_vrf_key(
        record: dict[str, Any], tenant_id: str, site_id: str, vlan_key: str,
    ) -> tuple[str, str] | None:
        source_key = _endpoint_vrf_key(record)
        if source_key is not None:
            return explicit_vrf_key(record, tenant_id)
        cache_key = (tenant_id, site_id, vlan_key)
        if cache_key not in vlan_vrf_cache:
            vlan_vrf_cache[cache_key] = endpoint_vlan_vrf_key(
                association_conn, tenant_id, site_id, vlan_key,
            )
        return vlan_vrf_cache[cache_key]

    try:
        mac_to_locations: dict[tuple[str, str, str, tuple[str, str], str], list[dict[str, Any]]] = {}
        for rec in all_mac_records:
            mac = _normalize_mac(rec.get('mac'))
            switch_id = str(rec.get('switch_id') or '').strip()
            port = str(rec.get('port') or '').strip()
            port_norm = normalize_interface_name(port).lower()
            scope = device_contexts.get(switch_id) or {}
            vlan_key = _endpoint_vlan_key(rec.get('vlan'))
            if (
                not mac or not switch_id or not port_norm or not scope.get('scope_valid')
                or not vlan_key
            ):
                continue
            tenant_id = str(scope['tenant_id'])
            site_id = str(scope['site_id'])
            vrf_key = mac_association_vrf_key(rec, tenant_id, site_id, vlan_key)
            if vrf_key is None:
                continue

            port_rows = interface_rows_by_port.get((switch_id, port_norm), [])
            port_row = port_rows[0] if len(port_rows) == 1 else None
            is_topology_link = (switch_id, port_norm) in uplink_ports
            port_evidence = _classify_endpoint_port(port_row, is_topology_link=is_topology_link)
            if port_evidence != 'access':
                continue

            key = (tenant_id, site_id, vlan_key, vrf_key, mac)
            mac_to_locations.setdefault(key, []).append({**rec, 'mac': mac, 'port_evidence': port_evidence})

        endpoints_to_save = []
        unresolved_scope_ip_addresses: set[str] = set()
        for arp in arp_entries:
            ip = _canonical_endpoint_ip(arp.get('ip'))
            mac_norm = _normalize_mac(arp.get('mac_raw') or arp.get('mac'))
            if not ip or not mac_norm:
                continue

            source_device_id = str(arp.get('device_id') or '').strip()
            scope = device_contexts.get(source_device_id) or {}
            if not scope.get('scope_valid'):
                # Keep unassigned/conflicting observations in the raw ARP source;
                # the IP-unique endpoint projection cannot safely own that scope.
                unresolved_scope_ip_addresses.add(ip)
                continue
            tenant_id = str(scope['tenant_id'])
            site_id = str(scope['site_id'])
            vlan_key = _endpoint_vlan_key(arp.get('vlan'))
            vrf_key = explicit_vrf_key(arp, tenant_id)
            if vrf_key == ('explicit_global', ''):
                vrf_value = 'global'
                vrf_context_status = 'explicit_global'
            elif vrf_key is not None:
                vrf_value = vrf_key[1]
                vrf_context_status = 'explicit_vrf'
            else:
                vrf_value = ''
                vrf_context_status = 'unknown'
            if vrf_key is not None and ip in interface_ips_by_scope.get((tenant_id, site_id, vrf_key), set()):
                # Router, switch, and other managed-interface IPs are not terminal
                # facts even when they appear in a device ARP table.
                continue

            locations = []
            if vlan_key and vrf_key is not None:
                locations = mac_to_locations.get(
                    (tenant_id, site_id, vlan_key, vrf_key, mac_norm),
                    [],
                )
            unique_access_ports = {
                (
                    str(item.get('switch_id') or ''),
                    normalize_interface_name(str(item.get('port') or '')).lower(),
                ): item
                for item in locations
            }
            best_loc = next(iter(unique_access_ports.values())) if len(unique_access_ports) == 1 else None
            endpoints_to_save.append({
                'ip': ip,
                'mac': mac_norm,
                # Keep ARP-only positive observations, but never label the source
                # router's SVI as the endpoint's final access switch/port.
                'device_id': str(best_loc.get('switch_id') or '') if best_loc else '',
                'port': str(best_loc.get('port') or '') if best_loc else '',
                'vlan': vlan_key or str(arp.get('vlan') or ''),
                'site': site_id,
                'tenant_id': tenant_id,
                'vrf': vrf_value,
                'vrf_context_status': vrf_context_status,
                'source_type': 'arp',
                'confidence': (
                    '98% (同租户/站点/VLAN/VRF 且有接入端口证据)'
                    if best_loc else '仅 ARP 正向观察，接入口未确认'
                ),
            })
    finally:
        association_conn.close()

    # ``network_endpoints.ip`` is globally unique.  Do not let iteration order
    # choose one of several same-IP observations from different scopes, MACs,
    # VLANs, VRFs, or access ports.
    endpoint_candidates_by_ip: dict[str, list[dict[str, Any]]] = {}
    for endpoint in endpoints_to_save:
        endpoint_candidates_by_ip.setdefault(str(endpoint.get('ip') or ''), []).append(endpoint)
    unprojectable_ip_addresses: set[str] = set(unresolved_scope_ip_addresses)
    deduplicated_endpoints: list[dict[str, Any]] = []
    for ip_address, candidates in endpoint_candidates_by_ip.items():
        identities = {
            (
                str(candidate.get('tenant_id') or ''),
                str(candidate.get('site') or ''),
                _endpoint_vrf_key(candidate),
                _endpoint_vlan_key(candidate.get('vlan')),
                _normalize_mac(candidate.get('mac')),
                str(candidate.get('device_id') or ''),
                normalize_interface_name(str(candidate.get('port') or '')).lower(),
            )
            for candidate in candidates
        }
        if ip_address in unprojectable_ip_addresses or len(identities) > 1:
            unprojectable_ip_addresses.add(ip_address)
            logger.info(
                "[Endpoint Collector] Keeping raw evidence for %s because one collection produced multiple scopes or identities",
                ip_address,
            )
            continue
        deduplicated_endpoints.append(candidates[0])
    endpoints_to_save = deduplicated_endpoints

    if device_ids is not None:
        # A scoped run may use globally cached ARP as evidence, but it must not
        # reassign or deactivate endpoint rows owned by devices outside scope.
        endpoints_to_save = _filter_endpoints_for_device_scope(endpoints_to_save, device_ids)

    if endpoints_to_save:
        try:
            conn = get_db_connection()
            try:
                candidate_ips = sorted({str(endpoint.get('ip') or '') for endpoint in endpoints_to_save})
                existing_before_refresh: dict[str, dict[str, Any]] = {}
                if candidate_ips:
                    placeholders = ','.join('?' for _ in candidate_ips)
                    previous_rows = conn.execute(
                        f"""SELECT ip, first_seen, switch_id, switch_port, vlan, vrf, site, is_active
                              FROM network_endpoints WHERE ip IN ({placeholders})""",
                        tuple(candidate_ips),
                    ).fetchall()
                    existing_before_refresh = {
                        str(row['ip']): dict(row) for row in previous_rows
                    }
                deactivation_scope_ids = (
                    complete_mac_device_ids
                    if device_ids is not None or partial_mac_coverage
                    else None
                )
                if deactivation_scope_ids is None:
                    if unprojectable_ip_addresses:
                        blocked_placeholders = ','.join('?' for _ in unprojectable_ip_addresses)
                        conn.execute(
                            f"UPDATE network_endpoints SET is_active = 0 WHERE ip NOT IN ({blocked_placeholders})",
                            tuple(sorted(unprojectable_ip_addresses)),
                        )
                    else:
                        conn.execute("UPDATE network_endpoints SET is_active = 0")
                elif deactivation_scope_ids:
                    scope_placeholders = ','.join('?' for _ in deactivation_scope_ids)
                    if unprojectable_ip_addresses:
                        blocked_placeholders = ','.join('?' for _ in unprojectable_ip_addresses)
                        conn.execute(
                            f"UPDATE network_endpoints SET is_active = 0 "
                            f"WHERE switch_id IN ({scope_placeholders}) AND ip NOT IN ({blocked_placeholders})",
                            (*tuple(sorted(deactivation_scope_ids)), *tuple(sorted(unprojectable_ip_addresses))),
                        )
                    else:
                        conn.execute(
                            f"UPDATE network_endpoints SET is_active = 0 WHERE switch_id IN ({scope_placeholders})",
                            tuple(sorted(deactivation_scope_ids)),
                        )

                last_seen = _beijing_now_iso()
                for ep in endpoints_to_save:
                    existing = existing_before_refresh.get(str(ep.get('ip') or ''))
                    if existing:
                        relation = _endpoint_scope_relation(conn, existing, ep)
                        if relation != 'same':
                            # The table is globally unique by IP.  Preserve an
                            # existing row from another or unresolved authority
                            # scope, including its prior active flag; keep the
                            # new source evidence in the independent ARP/MAC ledgers.
                            conn.execute(
                                'UPDATE network_endpoints SET is_active = ? WHERE ip = ?',
                                (existing['is_active'], ep['ip']),
                            )
                            logger.info(
                                "[Endpoint Collector] Skipping endpoint cache update for %s because scope is %s",
                                ep['ip'], relation,
                            )
                            continue
                    if (
                        partial_mac_coverage
                        and existing
                        and str(existing.get('switch_id') or '').strip()
                        and not str(ep.get('device_id') or '').strip()
                    ):
                        # ARP can still refresh raw IP/MAC evidence while one
                        # FDB device is missing. Do not turn that gap into a
                        # false loss of a previously confirmed switch port.
                        logger.info(
                            "[Endpoint Collector] Preserving last endpoint port for %s because MAC coverage is partial",
                            ep['ip'],
                        )
                        continue
                    if (
                        device_ids is not None
                        and existing
                        and str(existing['switch_id'] or '') not in device_ids
                    ):
                        logger.debug(
                            "[Endpoint Collector] Skipping scoped update for IP %s because its current owner is outside the selected device set",
                            ep['ip'],
                        )
                        continue
                    if existing:
                        first_seen = existing['first_seen']
                        old_sw = existing['switch_id']
                        old_port = existing['switch_port']
                        old_vl = existing['vlan']
                        if old_sw != ep['device_id'] or old_port != ep['port'] or old_vl != ep['vlan']:
                            import uuid
                            drift_id = str(uuid.uuid4())
                            conn.execute(
                                '''INSERT INTO endpoint_history (id, ip, mac, old_switch_id, old_switch_port, old_vlan, new_switch_id, new_switch_port, new_vlan, drift_type, detected_at)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'drift', ?)''',
                                (drift_id, ep['ip'], ep['mac'], old_sw, old_port, old_vl, ep['device_id'], ep['port'], ep['vlan'], last_seen)
                            )
                    else:
                        first_seen = last_seen
                    uid = f"{ep['ip']}_{ep['mac']}"
                    canonical_site_id = _resolve_endpoint_site_id(
                        conn,
                        ep.get('device_id'),
                        ep.get('site'),
                    )
                    normalized_vrf = str(ep.get('vrf') or '')
                    if ep.get('vrf_context_status') == 'explicit_global':
                        normalized_vrf = 'global'

                    conn.execute(
                        '''INSERT INTO network_endpoints (id, ip, mac, hostname, vendor, os_type, asset_type, switch_id, switch_port, vlan, vrf, site, source_type, confidence, first_seen, last_seen, is_active)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                           ON CONFLICT(ip) DO UPDATE SET
                               mac = excluded.mac,
                               hostname = excluded.hostname,
                               vendor = excluded.vendor,
                               os_type = excluded.os_type,
                               asset_type = excluded.asset_type,
                               switch_id = excluded.switch_id,
                               switch_port = excluded.switch_port,
                               vlan = excluded.vlan,
                               vrf = excluded.vrf,
                               site = excluded.site,
                               source_type = excluded.source_type,
                               confidence = excluded.confidence,
                               last_seen = excluded.last_seen,
                               is_active = 1
                           WHERE COALESCE(network_endpoints.site, '') <> ''
                             AND network_endpoints.site = excluded.site
                             AND COALESCE(network_endpoints.vrf, '') <> ''
                             AND network_endpoints.vrf = excluded.vrf''',
                        (uid, ep['ip'], ep['mac'], ep.get('hostname', ''), lookup_vendor(ep['mac']), ep.get('os_type', ''), ep.get('asset_type', 'host'), ep['device_id'], ep['port'], ep['vlan'], normalized_vrf, canonical_site_id, ep.get('source_type', 'arp'), ep['confidence'], first_seen, last_seen),
                    )
                conn.commit()
                logger.info(f"[Endpoint Collector] Successfully synced {len(endpoints_to_save)} endpoints to Network Source of Truth cache.")
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"[Endpoint Collector] Error writing to network_endpoints table: {e}")

    # Inventory reconciliation currently scans the whole CMDB. Keep it limited
    # to the unscoped full refresh; the scoped NSOT runner performs a scoped
    # Prefix projection separately.
    if device_ids is None and sync_inventory:
        try:
            sync_ip_inventory()
        except Exception as e:
            logger.error(f"[Endpoint Collector] Error syncing IP Inventory: {e}")

    elapsed = round(time.time() - t0, 1)
    logger.info(f"[Endpoint Collector] Finished endpoint cache sync in {elapsed}s.")


async def run_endpoint_collector_async():
    await asyncio.to_thread(run_endpoint_fact_collector)


def project_endpoint_evidence() -> None:
    """Publish persisted observations without waiting for the minute timer."""
    from services.ipam_discovery_service import run_ipam_discovery_projection
    try:
        run_ipam_discovery_projection()
    except Exception:
        logger.exception('[Endpoint Collector] Immediate IPAM projection failed; periodic projection will retry')


def run_endpoint_fact_collector(*, device_ids: set[str] | None = None) -> None:
    """Share one renewable lease between manual and scheduled SNMP cycles."""
    lease = acquire_scheduler_lock('endpoint_fact_collection', expire_seconds=max(60, ENDPOINT_FACT_INTERVAL_SECONDS * 2))
    if lease is None:
        logger.info('[Endpoint Collector] Another cycle is running; skipping this trigger')
        return
    with lease:
        try:
            run_endpoint_collector(refresh_arp=True, device_ids=device_ids, sync_inventory=False, snmp_only=True)
        finally:
            project_endpoint_evidence()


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
                current_protocol = normalize_route_protocol(
                    protocol_match.group(1) if protocol_match else 'static'
                )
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
                    routes.append({
                        'prefix': current_dest,
                        'mask': current_mask,
                        'next_hop': nh,
                        'protocol': current_protocol,
                        'interface': intf,
                        'metric': 0
                    })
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

        m_route = re.search(
            r'^(?P<proto>[A-Za-z])\*?(?:\s+(?P<qualifier>IA|EX2|E2|E1|L1|L2))?\s+'
            r'(?P<dest>\d+\.\d+\.\d+\.\d+)(?P<mask_len_part>/\d+)?',
            line
        )
        if m_route:
            gd = m_route.groupdict()
            proto = normalize_route_protocol(
                f"{gd['proto']} {gd.get('qualifier') or ''}"
            )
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
                routes.append({
                    'prefix': dest,
                    'mask': netmask,
                    'next_hop': next_hop,
                    'protocol': proto,
                    'interface': interface,
                    'metric': 0
                })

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
                routes.append({
                    'prefix': last_dest,
                    'mask': last_mask,
                    'next_hop': next_hop,
                    'protocol': last_proto,
                    'interface': interface,
                    'metric': 0
                })
                continue
            elif line:
                # If we encounter a non-empty line that doesn't match a next-hop,
                # we have moved past the multi-path block. Clear state.
                last_dest = None
                last_mask = None
                last_proto = None

    return routes


def _collect_device_vrfs(dev: dict) -> list[str]:
    import re
    platform = str(dev.get('platform') or 'cisco_ios').lower()
    if platform in ('huawei_vrp', 'h3c_comware'):
        cmd = "display ip vpn-instance"
    elif platform in ('juniper_junos',):
        cmd = "show instance"
    else:
        cmd = "show ip vrf"
        
    vrfs = ['default']
    configured = str(dev.get('vrf') or dev.get('vrf_name') or '').strip()
    if configured and configured.casefold() != 'default':
        vrfs.append(configured)

    def add_vrf(value: str) -> None:
        name = str(value or '').strip()
        if not name:
            return
        if name.casefold() == 'default':
            name = 'default'
        if all(existing.casefold() != name.casefold() for existing in vrfs):
            vrfs.append(name)

    try:
        output = _send_command(dev, cmd, force_refresh=True)
        if not output or "Invalid input" in output or "Unrecognized command" in output:
            return vrfs
            
        for raw_line in output.splitlines():
            line_strip = raw_line.strip()
            if not line_strip:
                continue
            # Some CLI transports retain a standalone device prompt even when
            # strip_prompt is enabled. A prompt is not a local routing context.
            if re.fullmatch(r'(?:\[[^\]]+\]|<[^>]+>|[A-Za-z0-9_.:-]+[>#])\s*', line_strip):
                continue
            if platform not in ('huawei_vrp', 'h3c_comware', 'juniper_junos'):
                if any(h in line_strip.lower() for h in ('name', 'default rd', 'protocols', 'interfaces')):
                    continue
                tokens = line_strip.split()
                if tokens and tokens[0] not in ('Name', 'Default', 'Loopback', 'Vlan'):
                    add_vrf(tokens[0])
            elif platform in ('huawei_vrp', 'h3c_comware'):
                if any(h in line_strip.lower() for h in ('vpn-instance', 'total', 'configured')):
                    continue
                if "vpn-instance name" in line_strip.lower():
                    m = re.search(r'name\s+and\s+id\s*:\s*(\S+)', line_strip, re.IGNORECASE)
                    if m:
                        add_vrf(m.group(1))
                else:
                    tokens = line_strip.split()
                    if tokens:
                        vrf_name = tokens[0]
                        if '(' in vrf_name:
                            vrf_name = vrf_name.split('(')[0]
                        add_vrf(vrf_name)
            elif platform == 'juniper_junos':
                m = re.search(r'Instance:\s*(\S+),', line_strip, re.IGNORECASE)
                if m:
                    add_vrf(m.group(1))
    except Exception as e:
        logger.debug(f"[Route Collector] Failed to collect VRFs from {dev.get('hostname')}: {e}")
        
    return vrfs


def _route_collection_vrf_candidates(dev: dict, known_vrfs: set[str] | None = None) -> list[str]:
    """Merge configured, previously known, and live-discovered route contexts."""
    candidates = {'default'}
    candidates.update(str(name).strip() for name in (known_vrfs or set()) if str(name).strip())
    configured = str(dev.get('vrf') or dev.get('vrf_name') or '').strip()
    if configured:
        candidates.add(configured)

    platform = str(dev.get('platform') or '').strip().lower()
    # SNMP's default context cannot enumerate newly configured VPN instances.
    # H3C/Huawei profile devices therefore need a read-only CLI inventory before
    # per-VRF route actions are dispatched, even when default SNMP already works.
    if platform in {'huawei_vrp', 'h3c_comware'}:
        try:
            candidates.update(_collect_device_vrfs(dev))
        except Exception as exc:
            logger.info(
                '[Route Collector] CLI VRF discovery failed for %s (%s); using configured/known contexts',
                dev.get('hostname') or dev.get('ip_address'), type(exc).__name__,
            )

    unique: dict[str, str] = {}
    # Set iteration is intentionally normalized so case-only aliases choose a
    # stable CLI spelling across workers and collector runs.
    for name in sorted(candidates, key=lambda value: (str(value).casefold(), str(value))):
        normalized = str(name or '').strip()
        if not normalized:
            continue
        key = normalized.casefold()
        if key == 'default':
            unique[key] = 'default'
        else:
            unique.setdefault(key, normalized)
    return sorted(unique.values(), key=lambda value: (value.casefold() != 'default', value.casefold()))


def _normalize_profile_route_records(
    device_id: str,
    vrf_name: str,
    records: list[dict],
) -> list[dict]:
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
        next_hop = str(
            record.get('next_hop')
            or record.get('nexthop')
            or record.get('next_hop_ip')
            or record.get('nexthop_ip')
            or ''
        ).strip()
        interface = str(
            record.get('interface')
            or record.get('outgoing_interface')
            or record.get('nexthop_if')
            or ''
        ).strip()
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


def run_route_collector(
    *,
    respect_collection_policy: bool = True,
    device_ids: set[str] | None = None,
    allow_full_rib: bool = False,
):
    """
    后台路由事实库同步任务（默认停用 — 铁律 #2）：
    严禁在生产网全量拉取核心/边界设备路由表（防止 SNMP/CLI 打爆控制平面 CPU）。
    请使用本地直连子网前缀树（ipam_radix_index_service）+ 盲区单 IP 精确查询替代。
    """
    env_allowed = os.getenv('IP_LOCATOR_ALLOW_FULL_RIB_COLLECTION', '').strip().lower() in {
        '1', 'true', 'yes', 'on',
    }
    if not allow_full_rib and not env_allowed:
        logger.warning(
            "[Route Collector] Full RIB collection is disabled by default (Iron Rule #2). "
            "Use connected-subnet Radix Tree + targeted single-IP lookup instead."
        )
        return {
            'status': 'disabled_by_policy',
            'reason': 'full_rib_collection_retired',
            'routes_collected': 0,
        }

    logger.info("[Route Collector] Starting route cache sync...")
    t0 = time.time()

    inventory_diagnostics: dict[str, int] = {}
    all_eligible = _load_eligible_devices(
        diagnostics=inventory_diagnostics,
        allow_snmp_only=True,
    )
    if device_ids is not None:
        all_eligible = [device for device in all_eligible if str(device.get('id') or '') in device_ids]
    route_devices, eligibility = _select_route_devices(
        all_eligible,
        respect_collection_policy=respect_collection_policy,
    )
    logger.info(
        "[Route Collector] Eligibility: policy_scope=%s inventory=%s not_online=%s unsupported_platform=%s "
        "no_credentials=%s online_with_credentials=%s selected=%s "
        "role=%s explicit=%s interface_evidence=%s policy_disabled=%s policy_ignored=%s no_l3_evidence=%s",
        'device_plan' if respect_collection_policy else 'nsot_independent',
        inventory_diagnostics['inventory_total'], inventory_diagnostics['not_online'],
        inventory_diagnostics['unsupported_platform'], inventory_diagnostics['no_credentials'],
        eligibility['credentialed_online'], eligibility['selected'], eligibility['role'],
        eligibility['explicit'], eligibility['interface_evidence'], eligibility['policy_disabled'],
        eligibility['policy_ignored'], eligibility['no_l3_evidence'],
    )

    if not route_devices:
        logger.info(
            "[Route Collector] No eligible L3 routing devices found. A device must be online, "
            "have usable credentials and have an L3 role or an observed L3/SVI interface. "
            "A plan-aware run may also use an explicit routes=true override or exclude routes=false."
        )
        return

    workers = min(5, len(route_devices))
    all_routes_to_save = []
    successful_device_vrfs: set[tuple[str, str]] = set()
    failed_device_vrfs: set[tuple[str, str]] = set()

    # Known non-default VRFs come from the CMDB and prior route snapshots.
    # This avoids opening SSH just to rediscover VRFs on every SNMP-capable
    # device. Newly discovered VRFs can still be collected through the CLI
    # fallback when a device has no usable SNMP route table.
    known_vrfs_by_device: dict[str, set[str]] = {}
    selected_device_ids = [str(device.get('id') or '') for device in route_devices]
    selected_device_ids = [device_id for device_id in selected_device_ids if device_id]
    if selected_device_ids:
        vrf_conn = get_db_connection()
        try:
            for start in range(0, len(selected_device_ids), 500):
                device_id_batch = selected_device_ids[start:start + 500]
                placeholders = ','.join('?' for _ in device_id_batch)
                vrf_rows = vrf_conn.execute(
                    f'''
                    SELECT i.device_id, v.vrf_name
                    FROM interfaces i
                    JOIN vrfs v ON v.id = i.vrf_id
                    WHERE i.device_id IN ({placeholders})
                      AND COALESCE(v.vrf_name, '') <> ''
                    UNION
                    SELECT device_id, vrf_name FROM route_table
                    WHERE device_id IN ({placeholders})
                      AND COALESCE(vrf_name, '') <> ''
                    UNION
                    SELECT device_id, vrf_name FROM route_cache
                    WHERE device_id IN ({placeholders})
                      AND COALESCE(vrf_name, '') <> ''
                    ''',
                    tuple(device_id_batch) * 3,
                ).fetchall()
                for row in vrf_rows:
                    device_id = str(row['device_id'] or '')
                    vrf_name = str(row['vrf_name'] or '').strip()
                    if device_id and vrf_name and vrf_name.casefold() != 'default':
                        known_vrfs_by_device.setdefault(device_id, set()).add(vrf_name)
        finally:
            vrf_conn.close()

    def normalize_snmp_routes(dev: dict, records: list[dict], vrf_name: str = 'default') -> list[dict]:
        normalized: list[dict] = []
        for record in records:
            route_prefix = str(record.get('prefix') or record.get('destination') or '').strip()
            if '/' not in route_prefix:
                raise RuntimeError('SNMP IP-FORWARD-MIB returned a route without a prefix length')
            address, mask = route_prefix.rsplit('/', 1)
            normalized.append({
                'device_id': dev['id'],
                'vrf_name': vrf_name,
                'prefix': address,
                'mask': mask,
                'next_hop': str(record.get('next_hop') or '').strip(),
                'protocol': str(record.get('protocol') or '').strip(),
                'interface': str(record.get('interface') or '').strip(),
                'metric': record.get('metric') if record.get('metric') is not None else 0,
                'preference': record.get('preference'),
            })
        if not normalized:
            raise RuntimeError('SNMP IP-FORWARD-MIB returned no usable route records')
        return normalized

    def _route_command(platform: str, vrf: str) -> str:
        if vrf == 'default':
            if any(token in platform for token in ('huawei', 'vrp', 'comware', 'h3c', 'hp')):
                return 'display ip routing-table'
            if platform == 'juniper_junos':
                return 'show route'
            return 'show ip route'
        if any(token in platform for token in ('huawei', 'vrp', 'comware', 'h3c', 'hp')):
            return f'display ip routing-table vpn-instance {vrf}'
        if platform == 'juniper_junos':
            return f'show route table {vrf}.inet.0'
        return f'show ip route vrf {vrf}'

    def _try_snmp_routes_for_vrf(dev: dict, vrf: str) -> list[dict] | None:
        """Return one complete SNMP route context, or None when it needs CLI fallback."""
        if not is_snmp_collection_enabled(dev):
            return None
        from services.vault_service import resolve_collector_credentials
        from services.snmp_service import collect_ip_forward_table

        snmp_profile = (resolve_collector_credentials(dev).get('snmp') or {})
        if not snmp_profile.get('configured'):
            return None
        version = str(snmp_profile.get('version') or '2c').strip().casefold()
        is_v3 = version in {'3', 'v3', 'snmpv3'}
        profile_context = str(snmp_profile.get('context_name') or '').strip()
        if vrf.casefold() == 'default':
            if profile_context and profile_context.casefold() != 'default':
                return None
            credentials: str | dict = dict(snmp_profile) if is_v3 else str(snmp_profile.get('community') or '')
        else:
            # VRF names are not portable SNMPv2c community suffixes. SNMPv3
            # supports contexts, so try the explicit matching context or the
            # conventional VRF-name context before opening an SSH session.
            if not is_v3 or (profile_context and profile_context.casefold() not in {'default', vrf.casefold()}):
                return None
            credentials = dict(snmp_profile)
            credentials['context_name'] = vrf
        target_ip = str(snmp_profile.get('server') or dev.get('ip_address') or '').strip()
        if not target_ip or (not is_v3 and not credentials):
            return None
        records = asyncio.run(collect_ip_forward_table(
            target_ip,
            credentials,
            port=int(snmp_profile.get('port') or 161),
            version=version,
            timeout=120,
        ))
        return normalize_snmp_routes(dev, records, vrf)

    def collect_device_routes(dev: dict) -> tuple[list[dict], set[str], set[str]]:
        if dev.get('platform_profile_id'):
            from services.platform_registry_service import execute_platform_action
            registry_user = {
                'id': f"route-collector:{dev.get('id')}",
                'username': 'route-collector',
                'role': 'Operator',
                'tenant_id': dev.get('tenant_id') or '',
            }
            device_id = str(dev.get('id') or '')
            vrfs = _route_collection_vrf_candidates(
                dev,
                known_vrfs_by_device.get(device_id, set()),
            )
            all_device_routes: list[dict] = []
            successful_vrfs: set[str] = set()
            failed_vrfs: set[str] = set()
            for vrf in vrfs:
                try:
                    snmp_routes = _try_snmp_routes_for_vrf(dev, vrf)
                except Exception as exc:
                    logger.info(
                        '[Route Collector] SNMP route collection for %s/%s failed (%s); using platform action',
                        dev.get('hostname') or dev.get('ip_address'), vrf, type(exc).__name__,
                    )
                    snmp_routes = None
                if snmp_routes is not None:
                    all_device_routes.extend(snmp_routes)
                    successful_vrfs.add(vrf)
                    continue

                action_code = 'get_route_table_vrf' if vrf != 'default' else 'get_route_table'
                try:
                    result = execute_platform_action(
                        str(dev['id']), action_code,
                        user=registry_user,
                        parameters={'vrf': vrf} if vrf != 'default' else None,
                    )
                    records = result.get('records') or []
                    if (
                        not result.get('success')
                        or str(result.get('parse_status') or '').strip().lower() != 'matched'
                        or not records
                    ):
                        failed_vrfs.add(vrf)
                        continue
                    normalized_routes = _normalize_profile_route_records(
                        str(dev['id']),
                        vrf,
                        records,
                    )
                    if not normalized_routes or len(normalized_routes) != len(records):
                        failed_vrfs.add(vrf)
                        continue
                    all_device_routes.extend(normalized_routes)
                    successful_vrfs.add(vrf)
                except Exception as exc:
                    failed_vrfs.add(vrf)
                    logger.debug(
                        "[Route Collector] Registry route collection failed for %s/%s: %s",
                        dev.get('hostname') or dev.get('ip_address'), vrf, exc,
                    )
            return all_device_routes, successful_vrfs, failed_vrfs

        ip = dev.get('ip_address')
        platform = str(dev.get('platform') or 'cisco_ios').lower()
        device_id = str(dev.get('id') or '')
        known_vrfs = sorted(known_vrfs_by_device.get(device_id, set()))

        all_device_routes: list[dict] = []
        successful_vrfs: set[str] = set()
        failed_vrfs: set[str] = set()
        snmp_default_succeeded = False

        # Query each known context independently. A successful default table
        # remains usable even if another VRF is unsupported by SNMP and its
        # CLI fallback fails.
        for vrf in ['default', *known_vrfs]:
            try:
                snmp_routes = _try_snmp_routes_for_vrf(dev, vrf)
            except Exception as exc:
                logger.info(
                    '[Route Collector] SNMP route collection for %s/%s failed (%s); using CLI fallback for this VRF',
                    dev.get('hostname') or ip, vrf, type(exc).__name__,
                )
                snmp_routes = None
            if snmp_routes is not None:
                all_device_routes.extend(snmp_routes)
                successful_vrfs.add(vrf)
                if vrf == 'default':
                    snmp_default_succeeded = True
                continue
            failed_vrfs.add(vrf)

        # A successful default SNMP table does not enumerate VPN instances.
        # Keep the fallback for other platforms, and always refresh H3C/Huawei
        # context inventory because those devices can add VRFs without updating
        # CMDB interfaces or the prior route snapshot first.
        cli_vrfs = set(known_vrfs) - successful_vrfs
        if not snmp_default_succeeded or platform in {'huawei_vrp', 'h3c_comware'}:
            try:
                cli_vrfs.update(_collect_device_vrfs(dev) or ['default'])
            except Exception as exc:
                logger.info(
                    '[Route Collector] CLI VRF discovery failed for %s (%s)',
                    dev.get('hostname') or ip, type(exc).__name__,
                )
                cli_vrfs.add('default')
        cli_vrfs.difference_update(successful_vrfs)
        cli_vrfs = sorted(cli_vrfs | ({'default'} if 'default' in failed_vrfs else set()))
        if cli_vrfs:
            from drivers.ssh_compat import is_ssh_port_open
            port = int(dev.get('port') or dev.get('management_port') or 22)
            if not is_ssh_port_open(ip, port):
                logger.warning(
                    '[Route Collector] SSH port %s is closed/unreachable for %s; retaining successful SNMP VRFs %s',
                    port, dev.get('hostname') or ip, sorted(successful_vrfs),
                )
            else:
                for vrf in cli_vrfs:
                    try:
                        output = _send_command(dev, _route_command(platform, vrf))
                        if not output or not output.strip():
                            failed_vrfs.add(vrf)
                            logger.debug(
                                '[Route Collector] Empty route output for %s/%s; preserving previous facts.',
                                dev.get('hostname') or ip, vrf,
                            )
                            continue
                        parsed = parse_routing_table(output, platform)
                        if not parsed:
                            failed_vrfs.add(vrf)
                            logger.debug(
                                '[Route Collector] Route output for %s/%s was not parsed; preserving previous facts.',
                                dev.get('hostname') or ip, vrf,
                            )
                            continue
                        for route in parsed:
                            route['device_id'] = dev['id']
                            route['vrf_name'] = vrf
                        all_device_routes.extend(parsed)
                        successful_vrfs.add(vrf)
                        failed_vrfs.discard(vrf)
                    except Exception as exc:
                        failed_vrfs.add(vrf)
                        logger.debug(
                            '[Route Collector] Failed to collect routes for VRF %s from %s: %s',
                            vrf, dev.get('hostname') or ip, exc,
                        )

        return all_device_routes, successful_vrfs, failed_vrfs

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(collect_device_routes, dev): dev for dev in route_devices}
        for future in as_completed(future_map):
            dev = future_map[future]
            try:
                device_routes, successful_vrfs, failed_vrfs = future.result()
                device_id = str(dev.get('id') or '')
                if device_id:
                    successful_device_vrfs.update((device_id, vrf) for vrf in successful_vrfs)
                    failed_device_vrfs.update((device_id, vrf) for vrf in failed_vrfs)
                    all_routes_to_save.extend(device_routes)
            except Exception as exc:
                device_id = str(dev.get('id') or '')
                if device_id:
                    failed_device_vrfs.add((device_id, 'unknown'))
                logger.debug(f"[Route Collector] Error from {dev.get('ip_address')}: {exc}")

    if successful_device_vrfs:
        try:
            conn = get_db_connection()
            try:
                for device_id, vrf_name in sorted(successful_device_vrfs):
                    conn.execute(
                        "DELETE FROM route_cache WHERE device_id = ? AND COALESCE(vrf_name, 'default') = ?",
                        (device_id, vrf_name),
                    )
                    conn.execute(
                        "DELETE FROM route_table WHERE device_id = ? AND COALESCE(vrf_name, 'default') = ?",
                        (device_id, vrf_name),
                    )
                last_update = _beijing_now_iso()
                for r in all_routes_to_save:
                    vrf_val = r.get('vrf_name') or 'default'
                    if (str(r.get('device_id') or ''), str(vrf_val)) not in successful_device_vrfs:
                        continue
                    rid = f"{r['device_id']}_{vrf_val}_{r['prefix']}_{r['mask']}_{r['next_hop']}_{r['interface']}"
                    conn.execute(
                        '''INSERT INTO route_cache (id, device_id, vrf_name, prefix, mask, next_hop, protocol, interface, metric, last_update)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                        (rid, r['device_id'], vrf_val, r['prefix'], r['mask'], r['next_hop'], r['protocol'], r['interface'], r['metric'], last_update)
                    )
                    
                    dest = r['prefix'] or ''
                    mask_val = r['mask'] or ''
                    if mask_val and '/' not in dest:
                        try:
                            if '.' in mask_val:
                                octets = [int(o) for o in mask_val.split('.')]
                                binary = ''.join(f'{o:08b}' for o in octets)
                                cidr = str(binary.count('1'))
                            else:
                                cidr = str(int(mask_val))
                            dest = f"{dest}/{cidr}"
                        except Exception:
                            dest = f"{dest}/24"
                    
                    pref_val = r.get('preference')
                    try:
                        pref_val = int(pref_val) if pref_val not in (None, '') else None
                    except (TypeError, ValueError):
                        pref_val = None
                    if pref_val is None:
                        pref_val = 1
                        proto_lower = (r.get('protocol') or '').lower()
                        if proto_lower in {'connected', 'local'}:
                            pref_val = 0
                        elif proto_lower in {'static', 'periodic_static', 'user_static'}:
                            pref_val = 1
                        elif proto_lower == 'eigrp':
                            pref_val = 90
                        elif proto_lower == 'ospf':
                            pref_val = 110
                        elif proto_lower == 'isis':
                            pref_val = 115
                        elif proto_lower == 'rip':
                            pref_val = 120
                        elif proto_lower == 'bgp':
                            pref_val = 200

                    conn.execute(
                        '''INSERT INTO route_table (
                            id, device_id, vrf_name, destination, next_hop, outgoing_interface, protocol, metric, preference, last_updated, active
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)''',
                        (rid, r['device_id'], vrf_val, dest, r['next_hop'], r['interface'], r['protocol'], r['metric'], pref_val, last_update)
                    )
                conn.commit()
                logger.info(
                    "[Route Collector] Synced %s routes across %s successful device/VRF tables; preserved previous facts for %s failed tables.",
                    len(all_routes_to_save),
                    len(successful_device_vrfs),
                    len(failed_device_vrfs),
                )
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"[Route Collector] Error writing routes: {e}")
    else:
        logger.warning(
            "[Route Collector] No device/VRF table completed route collection; existing route facts were preserved."
        )

    elapsed = round(time.time() - t0, 1)
    logger.info(f"[Route Collector] Finished route cache sync in {elapsed}s.")


async def run_route_collector_async():
    await asyncio.to_thread(run_route_collector)


def _canonical_mac_for_locate(raw_mac: str) -> str:
    """Normalize colon, hyphen, dotted, or bare hex MAC strings to aa:bb:cc:dd:ee:ff."""
    hex_digits = ''.join(ch for ch in str(raw_mac or '').strip().lower() if ch in '0123456789abcdef')
    if len(hex_digits) != 12:
        raise ValueError(f'Invalid MAC address format: {raw_mac}')
    return ':'.join(hex_digits[i:i + 2] for i in range(0, 12, 2))


def locate_mac_path(
    mac: str,
    *,
    site_id: str = '',
    authorized_device_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Locate a MAC address across current FDB snapshots, topology uplinks, and reverse ARP/ND."""
    t0 = time.time()
    normalized_mac = _canonical_mac_for_locate(mac)
    allowed_ids = {str(dev_id).strip() for dev_id in (authorized_device_ids or []) if str(dev_id).strip()}
    enforce_device_filter = authorized_device_ids is not None
    requested_site = str(site_id or '').strip()

    from services.ipam_current_fdb_observation_service import list_current_fdb_observations
    from services.ipam_current_endpoint_observation_service import list_current_endpoint_observations

    conn = get_db_connection()
    try:
        fdb_rows: list[dict[str, Any]] = []
        try:
            for row in list_current_fdb_observations(conn):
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
                for row in list_current_endpoint_observations(conn, observation_source=source):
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

        # Load topology links for uplink/next-hop detection
        uplink_by_dev_port: dict[tuple[str, str], list[dict[str, str]]] = {}
        try:
            link_rows = conn.execute(
                """SELECT tl.source_device_id, tl.source_port, tl.target_device_id, tl.target_port,
                          ds.hostname AS source_hostname, dt.hostname AS target_hostname
                     FROM topology_links tl
                     LEFT JOIN devices ds ON ds.id = tl.source_device_id
                     LEFT JOIN devices dt ON dt.id = tl.target_device_id"""
            ).fetchall()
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
        hit_device_ids = sorted({
            str(r.get('source_device_id') or '').strip()
            for r in [*fdb_rows, *arp_rows]
            if r.get('source_device_id')
        })
        if hit_device_ids:
            marks = ','.join('?' for _ in hit_device_ids)
            for dev in conn.execute(
                f'SELECT id, ip_address FROM devices WHERE id IN ({marks})',
                tuple(hit_device_ids),
            ).fetchall():
                device_ip_map[str(dev['id'])] = str(dev['ip_address'] or '')
    finally:
        conn.close()

    fdb_device_vlans = {
        (str(r.get('source_device_id') or '').strip(), str(r.get('vlan_id') or ''))
        for r in fdb_rows
    }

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
            downstream_observed = any(
                (n['neighbor_device_id'], vlan_str) in fdb_device_vlans
                for n in neighbors
            )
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
        'message': (
            '' if found else f'在当前授权范围的 MAC 表与 ARP/ND 快照中未找到 {normalized_mac.upper()}'
        ),
    }


async def locate_mac_path_async(
    mac: str,
    *,
    site_id: str = '',
    authorized_device_ids: list[str] | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        locate_mac_path,
        mac,
        site_id=site_id,
        authorized_device_ids=authorized_device_ids,
    )
