from __future__ import annotations
from contextlib import nullcontext
from datetime import datetime, timezone
import ipaddress
import logging
import os
import re
from typing import Any
from netmiko import ConnectHandler
try:
    from netmiko.ssh_dispatcher import CLASS_MAP, CLASS_MAP_BASE
    from netmiko.cisco import CiscoIosSSH
    CLASS_MAP['dptech_ios'] = CLASS_MAP_BASE['dptech_ios'] = CiscoIosSSH
except Exception:
    pass
from ntc_templates.parse import parse_output  # noqa: F401
from drivers.ssh_compat import build_netmiko_compatibility_kwargs
from services.collection_plan_service import resolve_collection_plan
from services.neighbor_collection_contract import assert_lldp_command
from services.network_access_limiter import limited_connect_handler
logger = logging.getLogger(__name__)
_LOG_SENSITIVE_COMMAND_RE = re.compile(r"(?i)\b(password|secret|community)\s+(?:0\s+)?\S+")
_YUNSHAN_ALIASES = ( 'huawei_yunshan', 'yunshan', 'yunshanos', 'yunshan_os', 'yunshan os',  'huawei_yunshan_os', 'huawei yunshan os', '华为云杉',)
_CISCO_ALIASES = ('cisco_ios', 'cisco', 'ios', 'iosxe', 'cisco_iosxe', 'cisco_xe')
_HUAWEI_VRP_ALIASES = ('huawei_vrp', 'huawei_vrpv8', 'huawei', 'vrp', 'ce', 'ce_vrp', 'ne', '华为vrp')
_H3C_VARIANTS = ('h3c_comware', 'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9')
_RUIJIE_ALIASES = ('ruijie_rgos', 'ruijie_os', 'ruijie', 'rgos')
_DPTECH_ALIASES = ('dptech', 'dptech_ios', 'dptech_conplat', 'dptech_conplat_fw')
_CONCRETE_PARSERS = {
    'huawei_vrp5', 'huawei_vrpv8', 'huawei_vrp_unknown',
    'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9', 'h3c_comware_unknown',
    'maipu_mypower_v6', 'maipu_mypower_v8', 'maipu_mypower_v9', 'maipu_mypower_unknown',
    'ruijie_rgos_v10', 'ruijie_rgos_v11', 'ruijie_rgos_v12', 'ruijie_rgos_unknown',
    'zte_rosng', 'zte_os_unknown', 'dptech_conplat_unknown',
}

def _safe_command_for_log(command: Any, max_length: int = 240) -> str:
    val = _LOG_SENSITIVE_COMMAND_RE.sub(r"\1 ********", str(command or '').strip()).replace('\r', '\\r').replace('\n', '\\n')
    return val[:max_length] + '...<truncated>' if len(val) > max_length else val
SUPPORTED_CATEGORIES = (
    'interfaces', 'neighbors', 'arp', 'mac_table', 'vlan', 'routing_table',
    'bgp', 'ospf', 'eigrp', 'isis', 'stp', 'rip', 'bfd', 'bgp_routes',
    'ntp', 'environment', 'fan', 'power', 'stack', 'transceiver', 'eth_trunk',
    'version', 'logs', 'interface_description', 'uptime', 'clock', 'cpu', 'memory',
)
PLATFORM_DEVICE_TYPE_MAP = {
    **dict.fromkeys(_CISCO_ALIASES, 'cisco_ios'),
    **dict.fromkeys(('cisco_nxos', 'nxos', 'nexus'), 'cisco_nxos'),
    **dict.fromkeys(('juniper_junos', 'juniper', 'junos'), 'juniper_junos'),
    **dict.fromkeys(('arista_eos', 'arista', 'eos'), 'arista_eos'),
    **dict.fromkeys((*_HUAWEI_VRP_ALIASES, *_YUNSHAN_ALIASES), 'huawei'),
    **dict.fromkeys(_H3C_VARIANTS, 'hp_comware'),
    **dict.fromkeys(_RUIJIE_ALIASES, 'ruijie_os'),
    **dict.fromkeys(('zte_zxros', 'zte', 'zxros'), 'zte_zxros'),
    **dict.fromkeys(('maipu', 'maipu_network'), 'maipu'),
    **dict.fromkeys(_DPTECH_ALIASES, 'dptech_ios'),
    **dict.fromkeys(('linux', 'ubuntu', 'centos', 'generic'), 'linux'),
}
NTC_PLATFORM_MAP = {
    **dict.fromkeys(_CISCO_ALIASES, 'cisco_ios'),
    **dict.fromkeys(('cisco_nxos', 'nxos', 'nexus'), 'cisco_nxos'),
    **dict.fromkeys(('juniper_junos', 'juniper', 'junos'), 'juniper_junos'),
    **dict.fromkeys(('arista_eos', 'arista', 'eos'), 'arista_eos'),
    **dict.fromkeys(_HUAWEI_VRP_ALIASES, 'huawei_vrp'),
    **dict.fromkeys(_YUNSHAN_ALIASES, 'huawei_yunshan'),
    **dict.fromkeys((*_H3C_VARIANTS, 'h3c', 'comware'), 'h3c_comware'),
    **dict.fromkeys(_RUIJIE_ALIASES, 'ruijie_rgos'),
    **dict.fromkeys(('zte_zxros', 'zte', 'zxros'), 'zte_zxros'),
    **dict.fromkeys(('maipu', 'maipu_network'), 'maipu'),
}
_PLATFORM_ALIAS: dict[str, str] = {
    **dict.fromkeys(_CISCO_ALIASES[1:], 'cisco_ios'),
    **dict.fromkeys(('nxos', 'nexus'), 'cisco_nxos'),
    **dict.fromkeys(('juniper', 'junos'), 'juniper_junos'),
    **dict.fromkeys(('arista', 'eos'), 'arista_eos'),
    **dict.fromkeys(('h3c', 'comware', 'h3c_comware_v7'), 'h3c_comware'),
    **dict.fromkeys((*_YUNSHAN_ALIASES, '华为 yunshan os（云杉）', '华为 yunshan os (云杉)'), 'huawei_yunshan'),
    **dict.fromkeys(('huawei', 'vrp', 'ce', 'ce_vrp', 'ne', '华为vrp'), 'huawei_vrp'),
    **dict.fromkeys(('ruijie', 'rgos', 'ruijie_os'), 'ruijie_rgos'),
    **dict.fromkeys(('zte', 'zxros'), 'zte_zxros'),
    **dict.fromkeys(('maipu', 'maipu_mypower', 'maipu_network'), 'maipu'),
    **dict.fromkeys(('dptech', 'dptech_conplat', 'dptech_conplat_fw'), 'dptech_ios'),
}

def _normalize_platform(raw: str) -> str:
    p = str(raw or '').lower().strip()
    return _PLATFORM_ALIAS.get(p, p)
_H3C_PROFILE_VARIANTS = {
    'hp_comware': 'h3c_comware_v5', 'h3c_comware_v3': 'h3c_comware_v3', 'h3c_comware': 'h3c_comware_v7',
    'h3c_comware9': 'h3c_comware_v9', 'h3c_comware_v5': 'h3c_comware_v5',
    'h3c_comware_v7': 'h3c_comware_v7', 'h3c_comware_v9': 'h3c_comware_v9',
}
_PROFILE_PARSER_VARIANTS = {
    **_H3C_PROFILE_VARIANTS,
    **{k: k for k in (
        'huawei_vrp5', 'huawei_yunshan', 'huawei_vrp_unknown', 'h3c_comware_unknown',
        'maipu_mypower_v6', 'maipu_mypower_v8', 'maipu_mypower_v9', 'maipu_mypower_unknown',
        'ruijie_rgos_v10', 'ruijie_rgos_v11', 'ruijie_rgos_v12', 'ruijie_rgos_unknown',
        'zte_zxros', 'zte_rosng', 'zte_os_unknown', 'dptech_conplat', 'dptech_conplat_unknown',
    )},
    'huawei_vrp8': 'huawei_vrpv8',
}

def _load_platform_profile_context(device_info: dict[str, Any]) -> dict[str, Any]:
    profile = {
        'platform_code': device_info.get('profile_platform_code') or device_info.get('platform_code'),
        'parser_platform': device_info.get('profile_parser_platform') or device_info.get('parser_platform'),
        'connection_driver': device_info.get('profile_connection_driver') or device_info.get('connection_driver'),
    }
    profile_id = str(device_info.get('platform_profile_id') or '').strip()
    if profile_id and not profile.get('platform_code'):
        try:
            from database import get_db_connection
            conn = get_db_connection()
            try:
                row = conn.execute( 'SELECT platform_code, parser_platform, connection_driver FROM platform_profiles WHERE id = ?',  (profile_id,),).fetchone()
                if row:
                    profile.update({k: row[k] for k in ('platform_code', 'parser_platform', 'connection_driver')})
            finally:
                conn.close()
        except Exception:
            pass
    return {k: str(v or '').strip().lower() for k, v in profile.items()}

def resolve_device_platform_context(device_info: dict[str, Any]) -> dict[str, Any]:
    from core.platform_utils import normalize_device_platform
    from core.textfsm import resolve_textfsm_parser_platform, resolve_textfsm_platform, resolve_textfsm_template_namespace
    from services.platform_registry_service import PLATFORM_CATALOG_METADATA
    raw_platform = str(device_info.get('platform') or '').strip().lower()
    profile = _load_platform_profile_context(device_info)
    profile_code, profile_parser = profile['platform_code'], profile['parser_platform']
    vendor = str(device_info.get('vendor') or '').strip().lower()
    public_platform = normalize_device_platform(vendor, raw_platform or profile_parser or profile_code or 'cisco_ios')
    if raw_platform in {'hp_comware', 'h3c_comware9'} or profile_code in _H3C_PROFILE_VARIANTS:
        public_platform = 'h3c_comware'
    parser_platform = _PROFILE_PARSER_VARIANTS.get(profile_code, '')
    if not parser_platform and profile_code:
        meta = PLATFORM_CATALOG_METADATA.get(profile_code) or {}
        fam, ver = str(meta.get('platform_family') or '').strip().lower(), str(meta.get('version') or '').strip().lower()
        if fam and ver and ver != 'common':
            parser_platform = _PROFILE_PARSER_VARIANTS.get( resolve_textfsm_template_namespace(fam, platform_family=fam, version=ver), '')
    if not parser_platform:
        parser_platform = next((_PROFILE_PARSER_VARIANTS[it] for it in (profile_parser, raw_platform, public_platform) if it in _PROFILE_PARSER_VARIANTS), '')
    if not parser_platform:
        ver = device_info.get('platform_version') or device_info.get('software_version') or device_info.get('version') or ''
        parser_platform = resolve_textfsm_parser_platform(profile_parser or raw_platform or public_platform, str(ver)) or profile_parser or raw_platform or public_platform
    catalog_platform = next( (it for it in (profile_code, parser_platform, profile_parser, raw_platform, public_platform) if it in COMMAND_CATALOG),  public_platform,)
    return {
        'raw_platform': raw_platform, 'public_platform': public_platform, 'catalog_platform': catalog_platform,
        'parser_platform': parser_platform, 'parser_family': resolve_textfsm_platform(parser_platform) or parser_platform,
        'profile_platform_code': profile_code, 'connection_driver': profile['connection_driver'] or raw_platform,
    }

def parse_device_cli_output(
    device_info: dict[str, Any], command: str, output: str, *,
    max_records: int | None = None, context: dict[str, Any] | None = None, template_filename: str | None = None,
    allow_auto_table: bool = False,
) -> dict[str, Any]:
    from core.textfsm import _looks_like_device_error, get_template_content, smart_parse_cli, template_action_code
    ctx = context or resolve_device_platform_context(device_info)
    dev_id, cmd_log = device_info.get('id') or device_info.get('hostname') or '<unknown>', _safe_command_for_log(command)
    logger.info(
        '[netops-cli] event=parser_start device_id=%s command=%r output_bytes=%s raw_platform=%s public_platform=%s profile_platform=%s parser_platform=%s parser_family=%s parser_template_version_id=%s',
        dev_id, cmd_log, len(str(output or '').encode('utf-8', errors='ignore')),
        ctx.get('raw_platform'), ctx.get('public_platform'), ctx.get('profile_platform_code'),
        ctx.get('parser_platform'), ctx.get('parser_family'), device_info.get('parser_template_version_id'),
    )
    try:
        if template_filename:
            from services.textfsm_sandbox_service import parse_template_in_sandbox
            exact_content, exact_source = get_template_content(template_filename)
            dev_err = _looks_like_device_error(str(output or ""))
            exact_recs = [] if dev_err else parse_template_in_sandbox(exact_content, str(output or ""))
            result = {
                "data": exact_recs, "success": not bool(dev_err), "template": template_filename,
                "template_source": exact_source, "message": f"设备返回错误回显: {dev_err}" if dev_err else "",
                "confidence": 1.0 if exact_recs else 0.0, "template_action_code": template_action_code(exact_content),
            }
        else:
            result = smart_parse_cli(
                output=str(output or ''), command=str(command or ''), platform=ctx['parser_platform'],
                version=str(device_info.get('version') or device_info.get('software_version') or ''),
                model=str(device_info.get('model') or ''),
                allow_auto_table=allow_auto_table,
            )
        records = _normalize_records(result.get('data') or [])
        if max_records is not None:
            records = records[:max(0, int(max_records))]
        template = str(result.get('template') or '').strip()
        template_source = result.get('template_source')
        associated_action = ''
        if template and template_source != 'auto-table':
            try:
                associated_action = template_action_code(get_template_content(template)[0])
            except Exception:
                pass
        dev_msg = str(result.get('message') or '')
        parse_status = 'device_error' if (not result.get('success', True) and dev_msg.startswith('设备返回错误回显')) else ('matched' if records else 'unmatched')
        if template_source == 'auto-table':
            parser = 'auto-table'
        else:
            parser = f"textfsm:{template}" if template else 'platform-parser'
        logger.info(
            '[netops-cli] event=parser_result device_id=%s command=%r parser=%s parser_platform=%s template=%s template_source=%s template_action_code=%s parse_status=%s record_count=%s confidence=%s device_message=%r',
            dev_id, cmd_log, parser, ctx['parser_platform'], template or '<none>', result.get('template_source') or '<none>',
            associated_action or '<none>', parse_status, len(records), result.get('confidence', 0.0), dev_msg,
        )
        return {
            'records': records, 'count': len(records), 'parser': parser, 'template': template or None,
            'template_source': result.get('template_source'), 'template_action_code': associated_action or None,
            'parser_platform': ctx['parser_platform'], 'parser_family': ctx['parser_family'],
            'parse_status': parse_status, 'confidence': result.get('confidence', 0.0), 'message': dev_msg,
        }
    except Exception as exc:
        logger.warning('[netops-cli] event=parser_failed device_id=%s platform=%s parser_platform=%s command=%r error_type=%s error=%s',
                       dev_id, ctx.get('public_platform'), ctx.get('parser_platform'), cmd_log, type(exc).__name__, exc)
        return {
            'records': [], 'count': 0, 'parser': 'platform-parser', 'template': None, 'template_source': None,
            'parser_platform': ctx['parser_platform'], 'parser_family': ctx['parser_family'],
            'parse_status': 'failed', 'confidence': 0.0, 'message': str(exc),
        }
ROLE_EXCLUDED_CATEGORIES: dict[str, set[str]] = { 'router': {'mac_table', 'vlan'},  'access': {'bgp', 'ospf', 'bfd', 'bgp_routes'},}
_HUAWEI_VRP_BASE: dict[str, list[str]] = {
    'interfaces': ['display interface brief'], 'neighbors': ['display lldp neighbor brief'],
    'arp': ['display arp all'], 'mac_table': ['display mac-address'], 'vlan': ['display vlan'],
    'routing_table': ['display ip routing-table'], 'bgp': ['display bgp peer'], 'ospf': ['display ospf peer'],
    'isis': ['display isis peer'], 'rip': ['display rip 1 neighbor'], 'bfd': ['display bfd session all'],
    'bgp_routes': ['display bgp routing-table'], 'ntp': ['display ntp-service status'],
    'environment': ['display environment'], 'fan': ['display fan', 'dis fan'], 'power': ['display power'],
    'stack': ['display stack'], 'eth_trunk': ['display eth-trunk'], 'version': ['display version'],
    'logs': ['display logbuffer last 30'], 'interface_description': ['display interface description'], 'uptime': ['display version'],
}
_H3C_COMWARE_BASE: dict[str, list[str]] = {
    'interfaces': ['display interface brief'], 'neighbors': ['display lldp neighbor-information list'],
    'arp': ['display arp all'], 'mac_table': ['display mac-address'], 'vlan': ['display vlan brief'],
    'routing_table': ['display ip routing-table'], 'bgp': ['display bgp peer ipv4 unicast'],
    'ospf': ['display ospf peer'], 'isis': ['display isis peer'], 'rip': ['display rip 1 neighbor'],
    'bfd': ['display bfd session'], 'bgp_routes': ['display bgp routing-table ipv4'],
    'ntp': ['display ntp-service status'], 'environment': ['display environment'], 'fan': ['display fan'],
    'power': ['display power'], 'stack': ['display irf'], 'eth_trunk': ['display link-aggregation verbose'],
    'version': ['display version'], 'logs': ['display logbuffer'],
    'interface_description': ['display interface brief description'], 'uptime': ['display version'],
}
_H3C_V5_BASE = { **{k: v for k, v in _H3C_COMWARE_BASE.items() if k not in {'isis', 'rip', 'bfd'}},  'bgp': ['display bgp peer'], 'bgp_routes': ['display bgp routing-table'],}
COMMAND_CATALOG: dict[str, dict[str, list[str]]] = {
    'cisco_ios': {
        'interfaces': ['show ip interface brief'], 'neighbors': ['show lldp neighbors'], 'arp': ['show arp'],
        'mac_table': ['show mac address-table'], 'vlan': ['show vlan brief'], 'routing_table': ['show ip route'],
        'bgp': ['show ip bgp summary'], 'ospf': ['show ip ospf neighbor'], 'eigrp': ['show ip eigrp neighbors'],
        'isis': ['show isis neighbors'], 'rip': ['show ip rip database'], 'bfd': ['show bfd neighbors details'],
        'eth_trunk': ['show etherchannel summary'], 'bgp_routes': ['show ip bgp'], 'ntp': ['show ntp status'],
        'environment': ['show environment temperature'], 'version': ['show version'], 'logs': ['show logging'],
        'interface_description': ['show interfaces description'], 'uptime': ['show version'],
    },
    'dptech_ios': {
        'interfaces': ['show interface status'], 'neighbors': ['show lldp neighbors'], 'arp': ['show arp all'],
        'mac_table': ['show mac-address-table'], 'vlan': ['show vlan'], 'ntp': ['show ntp status'],
        'bfd': ['show bfd session'], 'routing_table': ['show ip route'], 'environment': ['show environment'],
        'version': ['show version'], 'logs': ['show logging operlog recent'],
        'interface_description': ['show ip interface brief'], 'clock': ['show clock'], 'uptime': ['show version'],
    },
    'cisco_nxos': {
        'interfaces': ['show ip interface brief'], 'neighbors': ['show lldp neighbors detail'], 'arp': ['show ip arp'],
        'mac_table': ['show mac address-table'], 'vlan': ['show vlan brief'], 'routing_table': ['show ip route'],
        'bgp': ['show ip bgp summary'], 'ospf': ['show ip ospf neighbors'], 'isis': ['show isis neighbors'],
        'rip': ['show ip rip database'], 'bfd': ['show bfd neighbors'], 'eth_trunk': ['show port-channel summary'],
        'bgp_routes': ['show ip bgp'], 'ntp': ['show ntp peer-status'], 'environment': ['show environment'],
        'version': ['show version'], 'logs': ['show logging last 30'],
        'interface_description': ['show interface description'], 'uptime': ['show version'],
    },
    'juniper_junos': {
        'interfaces': ['show interfaces terse'], 'neighbors': ['show lldp neighbors'], 'arp': ['show arp no-resolve'],
        'mac_table': ['show ethernet-switching table'], 'vlan': ['show vlans'], 'routing_table': ['show route'],
        'bgp': ['show bgp summary'], 'ospf': ['show ospf neighbor'], 'isis': ['show isis adjacency'],
        'rip': ['show rip neighbor'], 'bfd': ['show bfd session'], 'eth_trunk': ['show lacp interfaces'],
        'bgp_routes': ['show route protocol bgp'], 'version': ['show version'],
        'logs': ['show log messages | last 30'], 'interface_description': ['show interfaces descriptions'],
        'uptime': ['show system uptime'],
    },
    'arista_eos': {
        'interfaces': ['show ip interface brief'], 'neighbors': ['show lldp neighbors detail'], 'arp': ['show arp'],
        'mac_table': ['show mac address-table'], 'vlan': ['show vlan'], 'routing_table': ['show ip route'],
        'bgp': ['show ip bgp summary'], 'ospf': ['show ip ospf neighbor'], 'isis': ['show isis neighbors'],
        'rip': ['show ip rip'], 'bfd': ['show bfd neighbors'], 'eth_trunk': ['show port-channel summary'],
        'bgp_routes': ['show ip bgp'], 'version': ['show version'], 'logs': ['show logging'],
        'interface_description': ['show interfaces description'], 'uptime': ['show version'],
    },
    'huawei_vrp': dict(_HUAWEI_VRP_BASE),
    'huawei_yunshan': {
        'interfaces': ['display interface brief'], 'neighbors': ['display lldp neighbor brief'],
        'arp': ['display arp'], 'mac_table': ['display mac-address'], 'version': ['display version'],
    },
    'huawei_vrpv8': {
        **_HUAWEI_VRP_BASE, 'routing_table': ['display ip routing-table verbose'], 'ospf': ['display ospf peer brief'],
        'ntp': ['display ntp status'], 'environment': ['display temperature all'], 'fan': ['display fan'],
    },
    'h3c_comware': dict(_H3C_COMWARE_BASE),
    'h3c_comware_v5': dict(_H3C_V5_BASE),
    'h3c_comware_v9': dict(_H3C_COMWARE_BASE),
    'h3c_comware_v3': dict(_H3C_V5_BASE),
    'ruijie_rgos': {
        'interfaces': ['show interface status'], 'neighbors': ['show lldp neighbors'], 'arp': ['show arp'],
        'vlan': ['show vlan'], 'routing_table': ['show ip route'], 'bgp': ['show ip bgp neighbors'],
        'ospf': ['show ip ospf neighbor'], 'environment': ['show temperature'], 'bfd': ['show bfd neighbors'],
        'fan': ['show fan'], 'cpu': ['show cpu'], 'logs': ['show logging'], 'power': ['show power'],
        'version': ['show version'], 'ntp': ['show ntp status'],
        'interface_description': ['show ip interface brief'], 'uptime': ['show version'],
    },
    'zte_zxros': {
        'interfaces': ['show interface brief'], 'neighbors': ['show lldp neighbor'], 'arp': ['show arp'],
        'mac_table': ['show mac table'], 'vlan': ['show vlan'], 'routing_table': ['show ip forwarding route'],
        'ospf': ['show ip ospf neighbor'], 'bgp': ['show ip bgp neighbors'], 'ntp': ['show ntp status'],
        'environment': ['show temperature detail'], 'fan': ['show fan'], 'power': ['show power'],
        'version': ['show version'], 'logs': ['show logging buffer almlog'],
        'interface_description': ['show ip interface brief'], 'clock': ['show clock'], 'uptime': ['show version'],
    },
    'maipu': {
        'interfaces': ['show interface switchport brief'], 'neighbors': ['show lldp neighbors'], 'arp': ['show arp'],
        'mac_table': ['show mac-address all'], 'vlan': ['show vlan'], 'routing_table': ['show ip route'],
        'environment': ['show environment'], 'fan': ['show system fan'], 'power': ['show system power'],
        'version': ['show version'], 'interface_description': ['show ip interface brief'],
        'clock': ['show clock'], 'ntp': ['show ntp status'], 'uptime': ['show version'],
    },
}
_STP_COMMANDS = {
    **dict.fromkeys(('cisco_ios', 'cisco_nxos', 'arista_eos', 'ruijie_rgos', 'zte_zxros', 'dptech_ios', 'maipu'), ['show spanning-tree']),
    **dict.fromkeys(('huawei_vrp', 'huawei_vrpv8', *_H3C_VARIANTS), ['display stp brief']),
    'juniper_junos': ['show spanning-tree interface'],
}
_ROUTING_SUMMARY_COMMANDS = {
    **dict.fromkeys(('cisco_ios', 'cisco_nxos', 'arista_eos', 'ruijie_rgos'), ['show ip route summary']),
    **dict.fromkeys(('huawei_vrp', 'huawei_vrpv8', *_H3C_VARIANTS), ['display ip routing-table statistics']),
    'juniper_junos': ['show route summary'],
}
for _p, _c in _STP_COMMANDS.items():
    COMMAND_CATALOG.setdefault(_p, {})['stp'] = _c
for _p, _c in _ROUTING_SUMMARY_COMMANDS.items():
    COMMAND_CATALOG.setdefault(_p, {})['routing_summary'] = _c
_REGISTRY_ACTION_BY_CATEGORY = {
    'neighbors': 'get_lldp_neighbors', 'interfaces': 'get_interface_brief', 'arp': 'get_arp_table',
    'mac_table': 'get_mac_table', 'vlan': 'get_vlan_table', 'routing_table': 'get_route_table',
    'bgp': 'get_bgp_neighbors', 'bgp_routes': 'get_bgp_routes', 'ospf': 'get_ospf_neighbors',
    'isis': 'get_isis_neighbors', 'stp': 'get_stp', 'eth_trunk': 'get_link_aggregation',
    'transceiver': 'get_transceivers', 'version': 'get_version', 'environment': 'get_temperature',
    'fan': 'get_fans', 'power': 'get_power', 'ntp': 'get_ntp_status', 'bfd': 'get_bfd_sessions',
    'logs': 'get_logbuffer', 'interface_description': 'get_interface_description',
    'uptime': 'get_uptime', 'stack': 'get_irf', 'clock': 'get_clock',
    'cpu': 'get_cpu', 'memory': 'get_memory',
}
_REGISTRY_VRF_ACTION_BY_CATEGORY = {
    'arp': 'get_arp_table_vrf', 'mac_table': 'get_mac_table_vrf', 'routing_table': 'get_route_table_vrf',
    'bgp': 'get_bgp_neighbors_vrf', 'bgp_routes': 'get_bgp_routes_vrf',
}
_CATEGORY_TO_COLLECTOR = {
    'neighbors': 'lldp', 'routing_table': 'routes', 'bgp_routes': 'bgp', 'bgp': 'bgp', 'ospf': 'ospf',
    'eigrp': 'eigrp', 'isis': 'isis', 'stp': 'stp', 'rip': 'rip', 'bfd': 'bfd',
    'mac_table': 'mac_table', 'vlan': 'vlan', 'arp': 'arp', 'interfaces': 'interface_status',
}

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _resolve_categories(
    categories: list[str] | None, role: str = '', device_info: dict[str, Any] | None = None,
    policy_override_categories: set[str] | None = None,
) -> list[str]:
    if not categories:
        base = list(SUPPORTED_CATEGORIES)
    else:
        req = [str(it).strip().lower() for it in categories if str(it).strip()]
        if invalid := [it for it in req if it not in SUPPORTED_CATEGORIES]:
            raise ValueError(f'Unsupported categories: {", ".join(sorted(set(invalid)))}')
        base = req
    if role and (excluded := ROLE_EXCLUDED_CATEGORIES.get(role.lower().strip())):
        base = [c for c in base if c not in excluded]
    if device_info:
        plan = resolve_collection_plan(device_info)["effective"]
        overrides = policy_override_categories or set()
        base = [c for c in base if c not in _CATEGORY_TO_COLLECTOR or c in overrides or bool(plan.get(_CATEGORY_TO_COLLECTOR[c], True))]
    return base

def _resolve_commands(platform: str, categories: list[str]) -> dict[str, list[str]]:
    from services.platform_registry_service import SYSTEM_PROFILES, normalize_platform_code, resolve_action_mapping
    norm_plat = _normalize_platform(platform)
    catalog = COMMAND_CATALOG.get(norm_plat, {})
    canonical_profile = normalize_platform_code(norm_plat)
    known_sys = any(it['platform_code'] == canonical_profile for it in SYSTEM_PROFILES)
    reg_ok = reg_exists = False
    if known_sys:
        try:
            from database import get_db_connection
            conn = get_db_connection()
            try:
                conn.execute("SELECT 1 FROM platform_profiles LIMIT 1").fetchone()
                reg_ok = True
                reg_exists = bool(conn.execute(  "SELECT 1 FROM platform_profiles WHERE platform_code = ? AND source = 'SYSTEM' LIMIT 1",  (canonical_profile,), ).fetchone())
            finally:
                conn.close()
        except Exception:
            reg_ok = False
    legacy_ok = os.environ.get("LEGACY_COMMAND_CATALOG_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
    resolved: dict[str, list[str]] = {}
    for cat in categories:
        if cat == 'transceiver':
            resolved[cat] = []
            continue
        action_code = None if cat == 'bgp_routes' else _REGISTRY_ACTION_BY_CATEGORY.get(cat)
        if action_code and known_sys and reg_ok and reg_exists:
            try:
                resolved[cat] = [resolve_action_mapping(canonical_profile, action_code)['command']]
            except Exception:
                resolved[cat] = catalog.get(cat, []) if legacy_ok else []
        else:
            resolved[cat] = catalog.get(cat, []) if legacy_ok else []
    for cmd in resolved.get('neighbors', []):
        assert_lldp_command(norm_plat, cmd, scenario_id='neighbor_lldp')
    return resolved

def _iter_namespace_templates(device_info: dict[str, Any], templates_catalog: list[dict[str, Any]] | None):
    from core.textfsm import _normalize_template_platform_family, _template_platform_candidates, list_templates, resolve_textfsm_platform
    from services.platform_registry_service import PLATFORM_CATALOG_METADATA
    ctx = resolve_device_platform_context(device_info)
    parser_plat = str(ctx.get("parser_platform") or "").strip().lower()
    profile_code = str(ctx.get("profile_platform_code") or "").strip().lower()
    profile_ver = str((PLATFORM_CATALOG_METADATA.get(profile_code) or {}).get("version") or "").strip().lower()
    concrete = parser_plat in _CONCRETE_PARSERS
    if concrete:
        namespaces = _template_platform_candidates(parser_plat)
    elif profile_ver and profile_ver not in {"common", "unknown"}:
        compat = _template_platform_candidates(profile_code or parser_plat)
        fam = resolve_textfsm_platform(parser_plat) or parser_plat
        namespaces = [ns for ns in compat if ns == fam or str(ns).endswith(f"_{profile_ver}")] or [parser_plat]
    else:
        namespaces = [parser_plat]
    all_tpls = templates_catalog if templates_catalog is not None else list_templates()
    for ns in namespaces:
        if not ns:
            continue
        fam = resolve_textfsm_platform(ns) or ns
        cat_fam = _normalize_template_platform_family(ns)
        if ns in {"maipu", "maipu_mypower"} or (ns == parser_plat and not concrete and not profile_ver):
            exp_ver = "common"
        elif ns == fam and not ns.endswith(("_v3", "_v5", "_v7", "_v8", "_v9", "_v10", "_v11", "_v12")):
            exp_ver = profile_ver or "common"
        else:
            ns_tpls = [it for it in all_tpls if str(it.get("filename") or "").lower().startswith(f"{ns.lower()}_")]
            exp_ver = next((str(it.get("version") or "").strip().lower() for it in ns_tpls if str(it.get("version") or "").strip().lower() not in {"", "common"}), None)
            if not exp_ver:
                sfx = ns.rsplit("_", 1)[-1]
                exp_ver = f"v{sfx}" if sfx.isdigit() else "common"
        same_ver = [
            it for it in all_tpls
            if str(it.get("platform_family") or it.get("platform") or "").strip().lower() == cat_fam
            and str(it.get("version") or "").strip().lower() == exp_ver
        ]
        yield ctx, ns, same_ver

def resolve_textfsm_operation_fallback(
    device_info: dict[str, Any], *, operational_category: str, action_code: str | None,
    templates_catalog: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from services.platform_registry_service import is_safe_read_command
    category = str(operational_category or "").strip().lower()
    req_action = str(action_code or "").strip().lower() or None
    ctx = resolve_device_platform_context(device_info)
    if not str(ctx.get("parser_platform") or "").strip():
        return {"status": "unsupported", "commands": [], "condition": "设备没有可确认的 parser platform"}
    driver = str(ctx.get("connection_driver") or "")
    cat_plat = str(ctx.get("catalog_platform") or ctx.get("parser_platform") or "").strip().lower()
    norm_cmds = { " ".join(str(c or "").strip().lower().split())  for c in COMMAND_CATALOG.get(_normalize_platform(cat_plat), {}).get(category, []) if str(c or "").strip()}
    for _, _, exact_tpls in _iter_namespace_templates(device_info, templates_catalog):
        cands = []
        if req_action:
            for it in exact_tpls:
                if str(it.get("action_code") or "").strip().lower() == req_action:
                    cmd = str(it.get("command") or "").strip()
                    if is_safe_read_command(cmd, driver):
                        cands.append({
                            "action_code": req_action, "command": cmd, "command_source": "textfsm_action_metadata",
                            "textfsm_template": it.get("filename"), "textfsm_source": it.get("source"), "status": "supported",
                            "condition": "当前发布 Registry action 缺失，使用同 parser/version 且绑定相同 action_code 的只读模板",
                        })
            if cands:
                return {"status": "supported", "commands": cands, "condition": None}
        for it in exact_tpls:
            cmd = str(it.get("command") or "").strip()
            tpl_act = str(it.get("action_code") or "").strip().lower()
            if cmd and " ".join(cmd.lower().split()) in norm_cmds and not (tpl_act and req_action and tpl_act != req_action) and is_safe_read_command(cmd, driver):
                cands.append({
                    "action_code": req_action, "command": cmd, "command_source": "legacy_catalog_textfsm",
                    "textfsm_template": it.get("filename"), "textfsm_source": it.get("source"), "status": "supported",
                    "condition": "当前发布 Registry action 缺失；Quick Ops 类别命令与同 parser/version TextFSM 模板精确匹配",
                })
        if cands:
            return {"status": "supported", "commands": cands, "condition": None}
    return {"status": "unsupported", "commands": [], "condition": "当前发布 action 缺失，且没有可精确关联的同 parser/version 安全 TextFSM 命令模板"}

def resolve_textfsm_template_for_command(
    device_info: dict[str, Any], command: str, *, action_code: str | None = None,
    operational_category: str | None = None, templates_catalog: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    from core.textfsm import _find_template, canonical_template_filename
    actual_cmd = " ".join(str(command or "").strip().lower().split())
    if not actual_cmd:
        return None
    wanted = str(action_code or "").strip().lower()
    for _, ns, same_ver in _iter_namespace_templates(device_info, templates_catalog):
        exact = [it for it in same_ver if " ".join(str(it.get("command") or "").strip().lower().split()) == actual_cmd]
        if not exact and (alias_path := _find_template(ns, actual_cmd)) is not None:
            try:
                alias_fn = canonical_template_filename(alias_path.name).lower()
                exact = [it for it in same_ver if str(it.get("filename") or "").strip().lower() == alias_fn]
            except ValueError:
                pass
        if wanted:
            exact = [it for it in exact if not str(it.get("action_code") or "").strip() or str(it.get("action_code") or "").strip().lower() == wanted]
            exact.sort(key=lambda it: 0 if str(it.get("action_code") or "").strip().lower() == wanted else 1)
        if exact:
            it = exact[0]
            return {"textfsm_template": it.get("filename"), "textfsm_source": it.get("source"), "template_action_code": it.get("action_code") or None}
    return None

def _execute_textfsm_operation_fallback( device_info: dict[str, Any], fallback: dict[str, Any], *, user: dict[str, Any], platform_action_session=None,) -> dict[str, Any]:
    cmd, tpl_fn = str(fallback.get("command") or "").strip(), str(fallback.get("textfsm_template") or "").strip()
    if not cmd or not tpl_fn:
        return {"success": False, "error_code": "UNSUPPORTED_ACTION", "error": "No exact TextFSM fallback"}
    from services.platform_registry_service import PlatformActionSession, is_safe_read_command
    ctx = resolve_device_platform_context(device_info)
    if not is_safe_read_command(cmd, str(ctx.get("connection_driver") or "")):
        return {"success": False, "error_code": "UNSAFE_COMMAND", "error": "Fallback command is not a safe read"}
    try:
        sess_ctx = nullcontext(platform_action_session) if platform_action_session is not None else PlatformActionSession(str(device_info.get("id") or ""), user=user)
        with sess_ctx as session:
            resp = session.send_command(cmd)
        output = str(getattr(resp, "output", resp if isinstance(resp, str) else "") or "")
        if not bool(getattr(resp, "success", True)):
            return {"success": False, "error_code": "CONNECTION_OR_COMMAND_FAILED", "error": str(getattr(resp, "error", "") or "") or "Read-only fallback command failed", "command": cmd}
        parsed = parse_device_cli_output(device_info, cmd, output, template_filename=tpl_fn, context=ctx)
        return {
            "success": True, "action_code": fallback.get("action_code"), "command": cmd,
            "command_source": fallback.get("command_source"), "raw_output": output,
            "records": parsed.get("records") or [], "parse_status": parsed.get("parse_status") or "unmatched",
            "parser": parsed.get("parser") or "textfsm", "parser_platform": parsed.get("parser_platform") or ctx.get("parser_platform"),
            "template": tpl_fn, "template_source": parsed.get("template_source") or fallback.get("textfsm_source"),
            "template_action_code": parsed.get("template_action_code"), "fallback_condition": fallback.get("condition"),
        }
    except Exception as exc:
        logger.warning("[netops-cli] event=textfsm_fallback_failed device_id=%s command=%r error_type=%s",
                       device_info.get("id") or "<unknown>", _safe_command_for_log(cmd), type(exc).__name__)
        return {"success": False, "error_code": "TEXTFSM_FALLBACK_FAILED", "error": str(exc), "command": cmd}

def _collect_registry_categories( device_info: dict[str, Any], platform: str, categories: list[str], platform_action_session=None, *, allow_auto_table: bool = False,) -> dict[str, dict[str, Any]]:
    from services.platform_registry_service import PlatformRegistryError, execute_platform_action
    user = {
        'id': f"collector:{device_info.get('id') or 'unknown'}", 'username': 'collector',
        'role': 'Operator', 'tenant_id': device_info.get('tenant_id') or '', '_trusted_service_identity': 'collector',
    }
    vrf = str(device_info.get('active_vrf') or device_info.get('vrf') or '').strip()
    results: dict[str, dict[str, Any]] = {}
    for cat in categories:
        action_code = (_REGISTRY_VRF_ACTION_BY_CATEGORY.get(cat) if vrf else None) or _REGISTRY_ACTION_BY_CATEGORY.get(cat)
        cat_res: dict[str, Any] = {
            'key': cat, 'success': False, 'commands': [], 'count': 0, 'records': [],
            'raw_outputs': [], 'parser': 'platform-registry', 'parse_status': 'failed',
        }
        try:
            if not action_code:
                raise PlatformRegistryError('UNSUPPORTED_ACTION', f'Category {cat} has no stable Platform Registry action_code')
            kwargs: dict[str, Any] = {
                'user': user, 'include_raw_output': True,
                'parameters': {'vrf': vrf} if vrf and action_code in _REGISTRY_VRF_ACTION_BY_CATEGORY.values() else None,
                'allow_auto_table': allow_auto_table,
            }
            if platform_action_session is not None:
                kwargs['_session'] = platform_action_session
            res = execute_platform_action(str(device_info['id']), action_code, **kwargs)
            cmd = res.get('command')
            recs = res.get('records') or []
            cat_res.update({
                'parser': res.get('parser') or 'platform-registry', 'command_source': 'platform_registry',
                'commands': [cmd] if cmd else [],
                'raw_outputs': [{'command': cmd, 'output': res['raw_output']}] if res.get('raw_output') is not None else [],
                'records': recs, 'count': len(recs), 'success': bool(res.get('success')),
                'parse_status': res.get('parse_status') or ('matched' if recs else 'unmatched'),
                'parser_selection': res.get('parser_selection') or 'automatic',
                'platform_release_id': res.get('platform_release_id'),
                'release_checksum': res.get('release_checksum'), 'command_checksum': res.get('command_checksum'),
            })
            for fld in ('source', 'adapter', 'parser_platform', 'template', 'template_source', 'template_action_code', 'parser_message', 'error', 'error_code'):
                if res.get(fld):
                    cat_res[fld] = res[fld]
        except PlatformRegistryError as exc:
            if exc.code == 'UNSUPPORTED_ACTION':
                plan = resolve_textfsm_operation_fallback(device_info, operational_category=cat, action_code=action_code)
                if fb := (plan.get('commands') or [None])[0]:
                    fb_res = _execute_textfsm_operation_fallback(device_info, fb, user=user, platform_action_session=platform_action_session)
                    fb_cmd = fb_res.get('command') or fb.get('command')
                    fb_recs = fb_res.get('records') or []
                    cat_res.update({
                        'command_source': fb.get('command_source'), 'commands': [fb_cmd],
                        'raw_outputs': [{'command': fb_cmd, 'output': fb_res['raw_output']}] if fb_res.get('raw_output') is not None else [],
                        'records': fb_recs, 'count': len(fb_recs), 'success': bool(fb_res.get('success')),
                        'parse_status': fb_res.get('parse_status') or ('matched' if fb_recs else 'unmatched'),
                        'parser': fb_res.get('parser') or 'textfsm', 'parser_platform': fb_res.get('parser_platform'),
                        'template': fb_res.get('template'), 'template_source': fb_res.get('template_source'),
                        'template_action_code': fb_res.get('template_action_code'), 'fallback_condition': fb_res.get('fallback_condition'),
                    })
                    if fb_res.get('error_code'):
                        cat_res['error_code'], cat_res['error'] = fb_res['error_code'], fb_res.get('error') or exc.message
                else:
                    cat_res.update({
                        'error_code': 'UNSUPPORTED_ACTION', 'error': plan.get('condition') or exc.message,
                        'fallback_condition': plan.get('condition'), 'parse_status': 'unsupported_by_platform',
                    })
            else:
                cat_res.update({'error_code': exc.code, 'error': exc.message, 'parse_status': 'failed'})
        except Exception as exc:
            cat_res['error'] = str(exc)
        results[cat] = cat_res
    return results

def _first_complete_pair(*pairs: tuple[str, str]) -> tuple[str, str]:
    return next(((u, p) for u, p in pairs if u and p), ('', ''))
_SLOW_CLI_TYPES = {'huawei', 'hp_comware', 'huawei_vrp', 'ruijie_os', 'zte_zxros', 'maipu'}

def _build_connection_params(device_info: dict[str, Any], auth_role: str = 'auto') -> dict[str, Any]:
    from services.vault_service import resolve_device_credentials
    raw_p, raw_v = str(device_info.get('platform') or '').lower().strip(), str(device_info.get('vendor') or '').lower().strip()
    platform = _normalize_platform(raw_p)
    dev_type = PLATFORM_DEVICE_TYPE_MAP.get(platform) or PLATFORM_DEVICE_TYPE_MAP.get(raw_p)
    if not dev_type or dev_type in ('dptech_conplat', 'dptech_conplat_fw', 'dptech'):
        dev_type = 'dptech_ios' if ('dptech' in raw_p or 'dptech' in raw_v) else (platform or 'cisco_ios')
    creds = resolve_device_credentials(device_info)
    normal = (creds.get('normal_username') or '', creds.get('normal_password') or '')
    admin = (creds.get('admin_username') or '', creds.get('admin_password') or '')
    role = str(auth_role or 'auto').lower().strip()
    username, password = _first_complete_pair(admin) if role == 'admin' else (_first_complete_pair(normal) if role == 'normal' else _first_complete_pair(normal, admin))
    params: dict[str, Any] = {
        'device_type': dev_type, 'host': device_info.get('ip_address'), 'username': username, 'password': password,
        'port': int(device_info.get('port') or device_info.get('management_port') or 22),
        'timeout': 20, 'session_timeout': 60, 'blocking_timeout': 30,
        'fast_cli': dev_type not in _SLOW_CLI_TYPES, 'global_delay_factor': 1.5 if dev_type in _SLOW_CLI_TYPES else 0.5,
        **build_netmiko_compatibility_kwargs(profile=device_info.get('ssh_algorithm_profile')),
    }
    if secret := (creds.get('enable_password') or device_info.get('secret') or ''):
        params['secret'] = secret
    return params

def _resolve_ntc_platform(platform: str) -> str:
    norm = str(platform or '').strip().lower()
    if mapped := NTC_PLATFORM_MAP.get(norm):
        return mapped
    from core.textfsm import resolve_textfsm_platform
    return resolve_textfsm_platform(norm) or norm

def _normalize_records(parsed: Any) -> list[dict[str, Any]]:
    norm = lambda it: {str(k).strip().replace('-', '_').lower(): v for k, v in it.items()} if isinstance(it, dict) else {'value': it}
    if isinstance(parsed, list):
        return [norm(it) for it in parsed]
    return [norm(parsed)] if isinstance(parsed, dict) else []

def _normalize_bgp_route_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for orig in records:
        rec = dict(orig)
        attrs = rec.get('attributes') or rec.get('ATTRIBUTES')
        if attrs and (rec.get('network') or rec.get('prefix')):
            toks = str(attrs).split()
            if toks:
                rec.setdefault('metric', toks[0] if toks[0].isdigit() else 0)
            if len(toks) >= 4:
                rec.setdefault('loc_pref', toks[1] if toks[1].isdigit() else 0)
                rec.setdefault('weight', toks[2] if toks[2].isdigit() else 0)
                rec.setdefault('as_path', ' '.join(toks[3:]))
            elif len(toks) == 3:
                rec.setdefault('loc_pref', 0)
                rec.setdefault('weight', toks[1] if toks[1].isdigit() else 0)
                rec.setdefault('as_path', toks[2])
            elif len(toks) == 2:
                rec.setdefault('loc_pref', 0)
                rec.setdefault('weight', 0)
                rec.setdefault('as_path', toks[1])
            if 'attributes' not in rec and 'ATTRIBUTES' in rec:
                rec['attributes'] = rec.pop('ATTRIBUTES')
        flags = str(rec.get('flags') or rec.get('status') or '')
        rec.setdefault('is_best', 1 if '>' in flags else 0)
        rec.setdefault('is_active', rec['is_best'])
        expanded.append(rec)
    return expanded

def _normalize_command_for_template_match(command: str) -> str:
    return re.sub(r'\s+', ' ', str(command or '').strip()).lower()

def _parse_with_ntc(platform: str, command: str, output: str) -> list[dict[str, Any]]:
    from core.textfsm import resolve_textfsm_platform, smart_parse_cli
    parser_plat = resolve_textfsm_platform(platform) or platform
    for cand_plat, cand_cmd in ( (platform, command),  *([(_resolve_ntc_platform(platform), command)] if _resolve_ntc_platform(platform) != parser_plat else []),):
        res = smart_parse_cli(output=output, command=cand_cmd, platform=cand_plat)
        if res.get('success') and res.get('data'):
            return _normalize_records(res['data'])
    if (
        resolve_textfsm_platform(platform) == 'h3c_comware'
        and _normalize_command_for_template_match(command) == 'display interface brief'
        and re.search(r'interface\s+physical', str(output or ''), re.I)
    ):
        alt = smart_parse_cli(output=output, command='display ip interface brief', platform=platform)
        if alt.get('success') and alt.get('data'):
            return _normalize_records(alt['data'])
    return []

def _parse_bfd_raw(output: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in (ln.strip() for ln in str(output or '').splitlines() if len(ln.strip()) >= 4):
        low = line.lower()
        if any(t in low for t in ('neighbor', 'address', 'session', 'state interface', 'ouraddr', 'peeraddr')):
            continue
        ip_m, st_m = re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', line), re.search(r'\b(up|down|admindown|admin-down|init|fail|failed)\b', low)
        if ip_m and st_m:
            if_m = re.search(r'\b([a-z]{1,6}[\w/-]*\d[\w./-]*)\b', line, re.I)
            records.append({'peer': ip_m.group(0), 'state': st_m.group(1), 'interface': if_m.group(1) if if_m else '', 'raw_line': line})
    return records

def _parse_bgp_raw(output: str, platform: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    local_as = int(m.group(1)) if (m := re.search(r'local AS(?: number)?\s*:?\s*(\d+)', output, re.I)) else 0
    states = {'established', 'idle', 'active', 'connect', 'opensent', 'openconfirm'}
    for line in (ln.strip() for ln in str(output or '').splitlines() if ln.strip()):
        toks = line.split()
        if len(toks) < 3:
            continue
        try:
            ipaddress.ip_address(toks[0])
        except ValueError:
            continue
        remote_as = toks[2] if (toks[1] == '4' and toks[2].isdigit()) else (toks[1] if toks[1].isdigit() else '')
        if len(toks) >= 8 and toks[-2].lower() in states:
            state_pfx, up_down = (toks[-1] if toks[-1].isdigit() else toks[-2]), toks[-3]
        else:
            state_pfx, up_down = toks[-1], toks[-2]
        records.append({'bgp_neigh': toks[0], 'neigh_as': remote_as, 'state_pfxrcd': state_pfx, 'up_down': up_down, 'local_as': local_as})
    return records

def _parse_ospf_raw(output: str, platform: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    tab_re = re.compile(r'^\s*([0-9.]+)\s+(\d+)\s+(\S+)\s+(\S+)\s+([0-9.]+)\s+(\S+)\s*$')
    area, iface, nid, nip = '0.0.0.0', '', None, None
    for line in (ln.strip() for ln in str(output or '').splitlines() if ln.strip()):
        if m := tab_re.match(line):
            records.append({'neighbor_id': m.group(1), 'state': m.group(3), 'address': m.group(5), 'interface': m.group(6), 'area_id': area})
        elif m := re.search(r'Area\s+([0-9.]+)\s+interface\s+([^\s\'(]+)', line, re.I):
            area = m.group(1)
            pm = re.search(r'interface\s+[0-9.]+\(([^)]+)\)', line, re.I)
            iface = pm.group(1) if pm else m.group(2)
        elif m := re.search(r'Router\s*ID:?\s*([0-9.]+)\s+Address:?\s*([0-9.]+)', line, re.I):
            nid, nip = m.group(1), m.group(2)
        elif (m := re.search(r'State:?\s*([a-zA-Z]+)', line, re.I)) and nid and nip:
            records.append({'neighbor_id': nid, 'address': nip, 'state': m.group(1), 'interface': iface, 'area_id': area})
            nid = nip = None
    return records

def _parse_dynamic_neighbor_raw(output: str, category: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if_re = re.compile(r'\b[A-Za-z][A-Za-z0-9./:-]*\d[A-Za-z0-9./:-]*\b')
    ip_re = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
    isis_re = re.compile(r'\b[0-9A-Fa-f]{2}(?:\.[0-9A-Fa-f]{4}){2}\b')
    st_re = re.compile(r'\b(full|up|down|init|established|active|inactive|adjacent|adjacency|two-way|loading|failed)\b', re.I)
    for line in (ln.strip() for ln in str(output or '').splitlines() if ln.strip()):
        low = line.lower()
        if any(m in low for m in ('invalid input', 'unrecognized', 'unknown command', 'not found', 'error')):
            continue
        ip_m, isis_m = ip_re.search(line), isis_re.search(line)
        if any(h in low for h in ('neighbor', 'address', 'interface', 'holdtime', 'uptime', 'system id')) and not ip_m and not isis_m:
            continue
        if category == 'rip' and (via := re.search(r'\bvia\s+((?:\d{1,3}\.){3}\d{1,3})', line, re.I)):
            peer = via.group(1)
        else:
            peer = ip_m.group(0) if ip_m else (isis_m.group(0) if isis_m else '')
        if peer:
            if_m, st_m = if_re.search(line), st_re.search(line)
            records.append({'neighbor_id': peer, 'address': peer, 'state': st_m.group(1) if st_m else 'discovered', 'interface': if_m.group(0) if if_m else '', 'area_id': '0.0.0.0'})
    return records

def _slice_int(line: str, start: int, end: int | None = None) -> int:
    seg = (line[start:end] if end is not None else line[start:]).strip() if len(line) > start else ''
    return int(seg) if seg.isdigit() else 0

def _parse_bgp_routes_raw(output: str, platform: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    lines = str(output or '').splitlines()
    current_prefix = ''
    if platform.startswith('juniper'):
        pfx_re = re.compile(r'\b(?:[0-9a-fA-F]{1,4}:){1,7}:?[0-9a-fA-F]{0,4}/\d{1,3}\b|\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b')
        lp, as_path = 100, ''
        for line in (ln.strip() for ln in lines if ln.strip()):
            if pm := pfx_re.search(line):
                current_prefix, lp, as_path = pm.group(0), 100, ''
            if lm := re.search(r'localpref\s*(\d+)', line, re.I):
                lp = int(lm.group(1))
            if am := re.search(r'AS\s*path:\s*([^,]+)', line, re.I):
                as_path = am.group(1).strip()
            if (tm := re.search(r'>?\s*to\s+([0-9a-fA-F.:]+)', line)) and current_prefix:
                best = '>' in line or '*' in line
                records.append({
                    'prefix': current_prefix, 'next_hop': tm.group(1), 'metric': 0, 'loc_pref': lp, 'weight': 0,
                    'as_path': as_path, 'is_best': int(best), 'is_active': int(best), 'status': 'best' if best else 'valid',
                })
        return records
    col_net, col_nh, col_met, col_lp, col_w, col_path, token_layout = 0, 20, 40, 47, 54, 61, False
    for ln in lines:
        if 'Network' in ln and ('Next Hop' in ln or 'NextHop' in ln):
            col_net = ln.index('Network')
            col_nh = ln.index('Next Hop') if 'Next Hop' in ln else ln.index('NextHop')
            token_layout = col_net == 0
            m_c = ln.find('MED') if 'NextHop' in ln else -1
            m_c = m_c if m_c != -1 else ln.find('Metric')
            col_met = m_c if m_c != -1 else col_nh + 20
            col_lp = ln.find('LocPrf') if ln.find('LocPrf') != -1 else col_met + 7
            w_c = ln.find('PrefVal') if 'NextHop' in ln else -1
            w_c = w_c if w_c != -1 else ln.find('Weight')
            col_w = w_c if w_c != -1 else col_lp + 7
            col_path = ln.find('Path') if ln.find('Path') != -1 else col_w + 7
            break
    flag_chars, past_header = set('*>sdhrifSeE?D '), False
    for raw_line in lines:
        if not past_header:
            if 'Network' in raw_line and ('Next Hop' in raw_line or 'NextHop' in raw_line):
                past_header = True
            continue
        if not raw_line.strip():
            continue
        if token_layout:
            toks = raw_line.split()
            pi = next((i for i, t in enumerate(toks) if re.match(r'^\d{1,3}(?:\.\d{1,3}){3}/\d{1,3}$', t)), None)
            if pi is None or len(toks) <= pi + 2:
                continue
            try:
                ipaddress.ip_address(toks[pi + 1])
            except ValueError:
                continue
            attrs = toks[pi + 2:]
            wi, p_idx = (2, 3) if len(attrs) >= 4 else (1, 2)
            flags = ''.join(toks[:pi])
            best = int('>' in flags)
            records.append({
                'prefix': toks[pi], 'next_hop': toks[pi + 1],
                'metric': int(attrs[0]) if attrs[0].isdigit() else 0,
                'loc_pref': int(attrs[1]) if len(attrs) >= 4 and attrs[1].isdigit() else 0,
                'weight': int(attrs[wi]) if len(attrs) > wi and attrs[wi].isdigit() else 0,
                'as_path': ' '.join(attrs[p_idx:]) if len(attrs) > p_idx else attrs[-1],
                'is_best': best, 'is_active': best, 'status': flags or '*',
            })
            continue
        fz = raw_line[:col_net] if len(raw_line) > col_net else raw_line
        if fz.strip() and not all(ch in flag_chars for ch in fz):
            continue
        status_flags = fz.rstrip()
        if len(raw_line) > col_net:
            nz = (raw_line[col_net:col_nh] if len(raw_line) > col_nh else raw_line[col_net:]).strip()
            if nz and '/' in nz:
                current_prefix = nz
            elif nz and re.match(r'^\d{1,3}(?:\.\d{1,3}){3}$', nz):
                current_prefix = nz + '/32'
        if not current_prefix or len(raw_line) <= col_nh:
            continue
        nhz = (raw_line[col_nh:col_met] if len(raw_line) > col_met else raw_line[col_nh:]).strip()
        nh_m = re.match(r'^(\d{1,3}(?:\.\d{1,3}){3})', nhz)
        nh = nh_m.group(1) if nh_m else (nhz.split()[0] if nhz.split() and ':' in nhz.split()[0] else '')
        try:
            ipaddress.ip_address(nh)
        except ValueError:
            continue
        best = int('>' in status_flags)
        records.append({
            'prefix': current_prefix, 'next_hop': nh,
            'metric': _slice_int(raw_line, col_met, col_lp),
            'loc_pref': _slice_int(raw_line, col_lp, col_w),
            'weight': _slice_int(raw_line, col_w, col_path),
            'as_path': raw_line[col_path:].strip() if len(raw_line) > col_path else '',
            'is_best': best, 'is_active': best, 'status': status_flags.strip() or '*',
        })
    return records

def _parse_aggregation_raw(output: str, platform: str = '') -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cur_parent = ''
    p_low = str(platform).lower()
    prefix = 'ae' if 'junos' in p_low else ('Port-Channel' if 'arista' in p_low else 'Port-channel')
    for line in (ln.strip() for ln in str(output or '').splitlines() if ln.strip()):
        if pm := re.search(r'(?i)(?:port-channel|portchannel|po|ae|bundle-ether)\s*(\d+)\s*\(([^)]*)\)', line):
            cur_parent, st = f"{prefix}{pm.group(1)}", pm.group(2)
            for mem, mst in re.findall(r'(?i)\b((?:gi|te|fa|et|eth|ethernet|xe|ge|et-\d[-/]\d+|[a-z]+-\d+/\d+/\d+)[\w./-]*)\(([^)]*)\)', line[pm.end():]):
                eff = mst or st
                records.append({
                    'PORT_CHANNEL': cur_parent, 'INTERFACE': mem, 'STATUS': eff,
                    'PROTOCOL': 'LACP' if re.search(r'(?i)lacp', line) else '',
                    'OPERATE_STATUS': 'up' if any(f in eff.upper() for f in ('P', 'S', 'U')) else 'down',
                })
        elif am := re.search(r'(?i)(?:aggregated interface|aggregate interface|eth-trunk)\s*[: ]\s*(\S+)', line):
            cur_parent = am.group(1)
        elif cur_parent and not line.lower().startswith(('group', 'port-channel', 'flags', 'protocol')):
            if (mm := re.match(r'(?i)([A-Za-z][\w./-]+)(?:\s+|\()', line)) and mm.group(1).lower() not in {'local', 'remote', 'actor'}:
                records.append({
                    'PORT_CHANNEL': cur_parent, 'INTERFACE': mm.group(1),
                    'STATUS': 'Selected' if re.search(r'(?i)selected|collecting|distributing|\(p\)', line) else 'Unselect',
                    'PROTOCOL': 'LACP' if re.search(r'(?i)lacp|collecting|distributing', line) else '',
                })
    return records
_STP_STATE_ALIASES = {
    'FWD': 'forwarding', 'FORWARD': 'forwarding', 'FORWARDING': 'forwarding', 'UP': 'forwarding', 'ACTIVE': 'forwarding',
    'BLK': 'blocking', 'BLOCKING': 'blocking', 'DISCARDING': 'blocking', 'LEARN': 'learning', 'LEARNING': 'learning',
    'LISTEN': 'listening', 'LISTENING': 'listening', 'DOWN': 'down', 'INACTIVE': 'down',
}
_STP_ROLE_ALIASES = { 'DESG': 'designated', 'DESIGNATED': 'designated', 'ROOT': 'root',  'ALTN': 'alternate', 'ALTERNATE': 'alternate', 'BACKUP': 'backup', 'MASTER': 'master',}

def _parse_stp_raw(output: str, platform: str = '') -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if_re = re.compile(r'\b(?:Gi|Fa|Te|Eth|Ethernet|GE|XGigabitEthernet|GigabitEthernet|ge-|xe-|et-|ae|Po|Port-channel|Bridge-Aggregation|Eth-Trunk)[A-Za-z0-9./:-]*\d[A-Za-z0-9./:-]*\b', re.I)
    st_re = re.compile(r'\b(FWD|FORWARDING|FORWARD|BLK|BLOCKING|DISCARDING|LEARN|LEARNING|LISTEN|LISTENING|DOWN|UP|ACTIVE|INACTIVE)\b', re.I)
    rl_re = re.compile(r'\b(ROOT|DESG|DESIGNATED|ALTN|ALTERNATE|BACKUP|MASTER|DISCARDING)\b', re.I)
    inst_re = re.compile(r'\b(?:MSTI?|INSTANCE|VLAN)\s*[-:]?\s*(\d+)\b', re.I)
    br_re = re.compile(r'\b(?:[0-9a-f]{4}\.){2}[0-9a-f]{4}\b', re.I)
    for line in (ln.strip() for ln in str(output or '').splitlines() if ln.strip()):
        if any(m in line.lower() for m in ('invalid input', 'unrecognized', 'unknown command', 'not found', 'error')):
            continue
        im, sm, rm = if_re.search(line), st_re.search(line), rl_re.search(line)
        if not im or (not sm and not rm):
            continue
        st, rl = (sm.group(1).upper() if sm else ''), (rm.group(1).upper() if rm else '')
        inst_m, br_m = inst_re.search(line), br_re.search(line)
        rec: dict[str, Any] = {
            'interface': im.group(0), 'state': _STP_STATE_ALIASES.get(st, st.lower() or 'discovered'),
            'role': _STP_ROLE_ALIASES.get(rl, rl.lower()), 'instance': inst_m.group(1) if inst_m else '0',
        }
        if br_m:
            rec['designated_bridge'] = br_m.group(0)
        records.append(rec)
    return records

def _parse_command_output(platform: str, category: str, command: str, output: str) -> list[dict[str, Any]]:
    if category == 'stp' and (raw_stp := _parse_stp_raw(output, platform)):
        return raw_stp
    try:
        records = _parse_with_ntc(platform, command, output)
    except Exception:
        records = []
    if category == 'bgp_routes':
        if raw_bgp := _parse_bgp_routes_raw(output, platform):
            return raw_bgp
        return _normalize_bgp_route_records(records) if records else []
    if records:
        return records
    norm_cmd = _normalize_command_for_template_match(command)
    padded = f' {norm_cmd} '
    if category == 'eth_trunk':
        return _parse_aggregation_raw(output, platform)
    if category == 'bfd' or ' bfd ' in padded:
        return _parse_bfd_raw(output)
    if category == 'routing_table':
        try:
            from services.ip_locator_service import parse_routing_table
            return parse_routing_table(output, platform)
        except Exception:
            return []
    if ' bgp ' in padded and 'summary' not in norm_cmd and 'peer' not in norm_cmd:
        return _parse_bgp_routes_raw(output, platform)
    if category == 'bgp' or (' bgp ' in padded and ('summary' in norm_cmd or 'peer' in norm_cmd)):
        return _parse_bgp_raw(output, platform)
    if category == 'ospf' or ' ospf ' in padded:
        return _parse_ospf_raw(output, platform)
    if category in {'eigrp', 'isis', 'rip'}:
        return _parse_dynamic_neighbor_raw(output, category)
    return []

def _build_base_payload(device_info: dict[str, Any], platform: str) -> dict[str, Any]:
    return {
        'device': {'id': device_info.get('id'), 'hostname': device_info.get('hostname'), 'ip_address': device_info.get('ip_address'), 'platform': platform},
        'collected_at': _utc_now_iso(), 'categories': [],
    }

def _finalize_payload(payload: dict[str, Any], requested_categories: list[str]) -> dict[str, Any]:
    cats = payload['categories']
    payload['summary'] = {
        'requested_categories': requested_categories,
        'successful_categories': sum(1 for it in cats if it.get('success')),
        'failed_categories': sum(1 for it in cats if not it.get('success')),
        'total_records': sum(int(it.get('count') or 0) for it in cats),
    }
    return payload

def collect_operational_data(
    device_info: dict[str, Any], categories: list[str] | None = None, auth_role: str = 'auto',
    policy_override_categories: set[str] | None = None, _platform_action_session=None, _connection_session=None,
    allow_auto_table: bool = False,
) -> dict[str, Any]:
    selected = _resolve_categories(categories, role=str(device_info.get('role') or '').strip(), device_info=device_info, policy_override_categories=policy_override_categories)
    requested = list(selected)
    optical_result: dict[str, Any] | None = None
    if 'transceiver' in selected:
        from services.snmp_librenms_optical_service import collect_librenms_optical
        col = collect_librenms_optical(device_info)
        ok, recs, err_code = bool(col.get('success')), col.get('records') or [], str(col.get('error_code') or '')
        optical_result = {
            'key': 'transceiver', 'success': ok, 'commands': [], 'count': len(recs), 'records': recs, 'raw_outputs': [],
            'parser': 'snmp-optical', 'source': 'snmp', 'adapter': col.get('adapter') or {},
            'parse_status': 'matched' if (ok and recs) else ('no_data' if ok else ('unsupported_by_platform' if err_code == 'UNSUPPORTED_VENDOR' else 'failed')),
            **({'error_code': err_code} if err_code else {}), **({'error': col['error']} if col.get('error') else {}),
        }
        selected = [c for c in selected if c != 'transceiver']
    from core.platform_utils import normalize_device_platform
    raw_plat = str(device_info.get('platform') or 'cisco_ios').strip().lower()
    platform = normalize_device_platform(device_info.get('vendor'), raw_plat)
    parser_plat = raw_plat if raw_plat in {'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9'} else platform
    cmds_by_cat = _resolve_commands(parser_plat, selected) if selected else {}
    conn_params = _build_connection_params(device_info, auth_role=auth_role) if selected else {}
    payload = _build_base_payload(device_info, platform)
    if optical_result is not None:
        payload['categories'].append(optical_result)
    if not selected:
        return _finalize_payload(payload, requested)
    registry_bound = bool(device_info.get('id') and device_info.get('platform_profile_id'))
    fallback_cat_map = COMMAND_CATALOG.get(_normalize_platform(parser_plat), {})
    reg_cats = [c for c in selected if c in _REGISTRY_ACTION_BY_CATEGORY or fallback_cat_map.get(c)] if registry_bound else []
    if reg_cats:
        payload['categories'].extend(_collect_registry_categories(device_info, platform, reg_cats, platform_action_session=_platform_action_session, allow_auto_table=allow_auto_table).values())
    if registry_bound:
        for cat in selected:
            if cat not in reg_cats:
                payload['categories'].append({
                    'key': cat, 'success': False, 'commands': [], 'count': 0, 'records': [], 'raw_outputs': [],
                    'parser': 'platform-registry', 'parse_status': 'unsupported_by_platform',
                    'error_code': 'UNSUPPORTED_ACTION', 'error': f'Category {cat} has no published platform action',
                })
        return _finalize_payload(payload, requested)
    conn_ctx = nullcontext(_connection_session) if _connection_session is not None else limited_connect_handler(device_info, ConnectHandler, **conn_params)
    with conn_ctx as client:
        if conn_params.get('secret'):
            try:
                client.enable()
            except Exception:
                pass
        parser_ctx = resolve_device_platform_context(device_info)
        eff_parser_plat = parser_ctx.get('parser_platform') or parser_plat
        for cat in selected:
            cat_cmds = cmds_by_cat.get(cat, [])
            cat_res: dict[str, Any] = {
                'key': cat, 'success': True, 'commands': cat_cmds, 'count': 0, 'records': [], 'raw_outputs': [],
                'parser': 'platform-parser', 'parser_platform': eff_parser_plat, 'templates': [], 'parse_status': 'unmatched',
            }
            if not cat_cmds:
                cat_res.update({'parse_status': 'unsupported_by_platform', 'message': f'Category {cat} is not configured for platform {platform}'})
                payload['categories'].append(cat_res)
                continue
            try:
                last_device_error: tuple[str, str, str] | None = None
                last_success_cmd: str | None = None
                had_records = False
                for cmd in cat_cmds:
                    out = client.send_command(cmd, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=45)
                    cat_res['raw_outputs'].append({'command': cmd, 'output': out})
                    try:
                        pr = parse_device_cli_output(device_info, cmd, out, context=parser_ctx, allow_auto_table=(allow_auto_table and cat != 'clock'))
                        recs = pr.get('records') or []
                        if pr.get('parse_status') == 'device_error':
                            if not had_records:
                                cat_res['parse_status'] = 'device_error'
                                cat_res['parser_message'] = pr.get('message') or ''
                            last_device_error = (cmd, str(pr.get('message') or out), str(pr.get('message') or out)[:200])
                        if recs:
                            cat_res['parser'] = pr.get('parser') or 'platform-parser'
                            cat_res['parser_platform'] = pr.get('parser_platform') or cat_res['parser_platform']
                            cat_res['parse_status'] = pr.get('parse_status') or 'matched'
                            for fld in ('template', 'template_source', 'template_action_code', 'parser_message'):
                                if pr.get(fld):
                                    cat_res[fld] = pr[fld]
                            if (tpl := str(pr.get('template') or '').strip()) and tpl not in cat_res['templates']:
                                cat_res['templates'].append(tpl)
                        elif recs := _parse_command_output(eff_parser_plat, cat, cmd, out):
                            cat_res['parser'], cat_res['parse_status'] = 'platform-parser', 'matched'
                        if recs:
                            had_records = True
                            last_success_cmd = cmd
                            cat_res['records'].extend(recs)
                            cat_res['count'] = len(cat_res['records'])
                            cat_res['parse_status'] = 'matched'
                    except Exception as pexc:
                        cat_res.setdefault('parse_errors', []).append({'command': cmd, 'error': str(pexc)})
                if (dev_id := str(device_info.get('id') or '').strip()) and (act_code := _REGISTRY_ACTION_BY_CATEGORY.get(cat)):
                    from services.quick_ops_capability_service import classify_device_error, record_device_action_capability
                    if had_records and last_success_cmd is not None:
                        record_device_action_capability(
                            device_id=dev_id, action_code=act_code, tenant_id=str(device_info.get('tenant_id') or ''),
                            status='supported', reason='', command=last_success_cmd,
                        )
                    elif last_device_error is not None:
                        err_cmd, err_raw, err_snippet = last_device_error
                        cap_st, cap_reason = classify_device_error(err_raw)
                        record_device_action_capability(
                            device_id=dev_id, action_code=act_code, tenant_id=str(device_info.get('tenant_id') or ''),
                            status=cap_st, reason=cap_reason, command=err_cmd, error_snippet=err_snippet,
                        )
            except Exception as exc:
                cat_res.update({'success': False, 'error': str(exc), 'parse_status': 'failed'})
            payload['categories'].append(cat_res)
    return _finalize_payload(payload, requested)

def collect_custom_command_data(device_info: dict[str, Any], command: str, auth_role: str = 'auto') -> dict[str, Any]:
    ctx = resolve_device_platform_context(device_info)
    conn_params = _build_connection_params(device_info, auth_role=auth_role)
    commands = [ln.strip() for ln in str(command or '').splitlines() if ln.strip()]
    if not commands:
        raise ValueError('Command cannot be empty')
    dev_id, dev_type = device_info.get('id') or device_info.get('hostname') or '<unknown>', conn_params.get('device_type')
    logger.info('[netops-cli] event=custom_command_prepare device_id=%s raw_platform=%s public_platform=%s parser_platform=%s connection_driver=%s device_type=%s secret_configured=%s command_count=%s commands=%r',
                dev_id, device_info.get('platform') or '<empty>', ctx.get('public_platform'), ctx.get('parser_platform'),
                ctx.get('connection_driver'), dev_type, bool(conn_params.get('secret')), len(commands), [_safe_command_for_log(c) for c in commands])
    payload = _build_base_payload(device_info, ctx['public_platform'])
    cat_res: dict[str, Any] = {
        'key': 'custom_command', 'success': True, 'commands': commands, 'count': 0, 'records': [], 'raw_outputs': [],
        'parser': 'platform-parser', 'parser_platform': ctx['parser_platform'], 'templates': [], 'parse_status': 'unmatched',
    }
    try:
        with limited_connect_handler(device_info, ConnectHandler, **conn_params) as client:
            try:
                prompt = str(client.find_prompt())
            except Exception as pexc:
                prompt = '<unavailable>'
                logger.warning('[netops-cli] event=custom_prompt_failed device_id=%s device_type=%s error_type=%s error=%s', dev_id, dev_type, type(pexc).__name__, pexc)
            logger.info('[netops-cli] event=custom_session_ready device_id=%s device_type=%s prompt=%r secret_configured=%s ruijie_session_auto_enable=%s',
                        dev_id, dev_type, prompt, bool(conn_params.get('secret')), dev_type == 'ruijie_os')
            if conn_params.get('secret'):
                try:
                    client.enable()
                    logger.info('[netops-cli] event=custom_enable_success device_id=%s device_type=%s', dev_id, dev_type)
                except Exception as eexc:
                    logger.warning('[netops-cli] event=custom_enable_failed device_id=%s device_type=%s error_type=%s error=%s', dev_id, dev_type, type(eexc).__name__, eexc)
            try:
                for item in commands:
                    cmd_log = _safe_command_for_log(item)
                    out = client.send_command(item, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=45)
                    logger.info('[netops-cli] event=custom_command_response device_id=%s command=%r output_bytes=%s output_lines=%s',
                                dev_id, cmd_log, len(str(out or '').encode('utf-8', errors='ignore')), len(str(out or '').splitlines()))
                    cat_res['raw_outputs'].append({'command': item, 'output': out})
                    try:
                        pr = parse_device_cli_output(device_info, item, out, context=ctx)
                        recs = pr['records']
                        if pr['parse_status'] == 'device_error':
                            cat_res.update({'success': False, 'error_code': 'DEVICE_COMMAND_ERROR', 'error': pr.get('message') or 'Device rejected the command'})
                            if not cat_res['records']:
                                cat_res['parse_status'] = 'device_error'
                        cat_res['parser'], cat_res['parser_platform'] = pr['parser'], pr['parser_platform']
                        if pr.get('template') and pr['template'] not in cat_res['templates']:
                            cat_res['templates'].append(pr['template'])
                        if pr['parse_status'] == 'failed' and cat_res['parse_status'] != 'matched':
                            cat_res['parse_status'] = 'failed'
                        if recs:
                            cat_res['records'].extend(recs)
                            cat_res['count'] = len(cat_res['records'])
                            cat_res['parse_status'] = 'matched'
                    except Exception as pexc:
                        logger.warning('[netops-cli] event=custom_parse_failed device_id=%s command=%r error_type=%s error=%s', dev_id, cmd_log, type(pexc).__name__, pexc)
                        cat_res.setdefault('parse_errors', []).append({'command': item, 'error': str(pexc)})
                        if cat_res['parse_status'] != 'matched':
                            cat_res['parse_status'] = 'failed'
            except Exception as exc:
                logger.error('[netops-cli] event=custom_command_failed device_id=%s device_type=%s error_type=%s error=%s', dev_id, dev_type, type(exc).__name__, exc)
                cat_res.update({'success': False, 'error': str(exc), 'parse_status': 'failed'})
    except Exception as exc:
        logger.error('[netops-cli] event=custom_session_failed device_id=%s raw_platform=%s public_platform=%s parser_platform=%s device_type=%s secret_configured=%s error_type=%s error=%s',
                     dev_id, device_info.get('platform') or '<empty>', ctx.get('public_platform'), ctx.get('parser_platform'), dev_type, bool(conn_params.get('secret')), type(exc).__name__, exc)
        raise
    if cat_res.get('parse_status') == 'failed' and cat_res.get('records'):
        cat_res['parse_status'] = 'matched'
    elif cat_res.get('parse_status') == 'failed' and cat_res.get('raw_outputs') and not cat_res.get('parse_errors'):
        cat_res['parse_status'] = 'unmatched'
    payload['categories'].append(cat_res)
    return _finalize_payload(payload, ['custom_command'])
