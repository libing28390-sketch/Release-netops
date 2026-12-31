"""Platform registry and the single read-only action execution boundary."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import logging
from pathlib import Path
import re
import time
from typing import Any
import uuid
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from services.playbook_output_service import protect_output
logger = logging.getLogger(__name__)
PLATFORM_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
TEMPLATE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_ACTION_CODE_RE = re.compile(r"[a-z][a-z0-9_]{2,63}")
ALLOWED_CONNECTION_DRIVERS = {
    "netmiko", "scrapli", "mock", "cisco_ios", "cisco_xe", "cisco_nxos", "cisco_xr", "cisco_asa",
    "huawei_vrp", "hp_comware",
    "juniper_junos", "arista_eos", "zte_zxros", "ruijie_os", "dptech_ios", "maipu",
    "raisecom_ros", "hillstone_stoneos",
}
CONNECTION_DRIVER_TO_IMPLEMENTATION = {
    d: "netmiko" for d in (
        "cisco_ios", "cisco_xe", "cisco_nxos", "cisco_xr", "cisco_asa",
        "huawei_vrp", "hp_comware", "juniper_junos", "arista_eos",
        "zte_zxros", "ruijie_os", "dptech_ios", "maipu", "raisecom_ros", "hillstone_stoneos",
    )
}
ACTION_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {"action_code": "get_version", "name_zh": "设备信息", "name_en": "Device Information", "purpose": "设备版本和型号", "risk": "low", "consumers": ["discovery", "inspection", "automation"], "fields": ["version"], "optional_fields": ["vendor", "model"], "max_records": 8},
    {"action_code": "get_lldp_neighbors", "name_zh": "LLDP邻居", "name_en": "LLDP Neighbors", "purpose": "拓扑邻居发现", "risk": "low", "consumers": ["topology", "discovery"], "fields": ["local_interface", "remote_device", "remote_interface"], "max_records": 5000},
    {"action_code": "get_interface_brief", "name_zh": "接口状态", "name_en": "Interface Status", "purpose": "接口状态采集", "risk": "low", "consumers": ["cmdb", "inspection"], "fields": ["interface"], "optional_fields": ["admin_status", "oper_status", "ip_address"], "max_records": 2000},
    {"action_code": "get_interfaces", "name_zh": "接口详情", "name_en": "Interface Details", "purpose": "接口详情采集", "risk": "low", "consumers": ["cmdb", "inspection"], "fields": ["interface", "description", "speed", "mac_address"], "max_records": 2000},
    {"action_code": "get_ip_interfaces", "name_zh": "三层接口", "name_en": "Layer 3 Interfaces", "purpose": "接口 IP 采集", "risk": "low", "consumers": ["cmdb", "ip_locator"], "fields": ["interface", "ip_address", "prefix_length"], "max_records": 2000},
    {"action_code": "get_link_aggregation", "name_zh": "Eth-Trunk/链路聚合", "name_en": "Eth-Trunk / Link Aggregation", "purpose": "聚合口采集", "risk": "low", "consumers": ["topology", "cmdb"], "fields": ["group", "interface", "member"], "max_records": 1000},
    {"action_code": "get_bfd_sessions", "name_zh": "BFD会话", "name_en": "BFD Sessions", "purpose": "BFD 会话采集", "risk": "low", "consumers": ["inspection", "topology"], "fields": ["local_discriminator", "remote_discriminator", "source_ip", "destination_ip", "status", "holdtime", "interface"], "max_records": 2000},
    {"action_code": "get_ntp_status", "name_zh": "NTP同步", "name_en": "NTP Synchronization", "purpose": "NTP 同步状态采集", "risk": "low", "consumers": ["inspection", "monitoring"], "fields": ["clock_status", "clock_stratum", "reference_clock_id"], "optional_fields": ["service_status", "reference_time", "poll_interval", "clock_jitter", "stability", "root_delay", "root_dispersion"], "max_records": 8},
    {"action_code": "get_logbuffer", "name_zh": "日志概览", "name_en": "Log Overview", "purpose": "设备日志采集", "risk": "low", "consumers": ["inspection", "automation"], "fields": ["timestamp", "hostname", "module", "severity", "mnemonic"], "optional_fields": ["message"], "max_records": 5000},
    {"action_code": "get_interface_description", "name_zh": "接口配置", "name_en": "Interface Configuration", "purpose": "接口描述和状态采集", "risk": "low", "consumers": ["topology", "cmdb", "inspection"], "fields": ["interface", "link", "protocol"], "optional_fields": ["primary_ip", "main_ip", "description", "speed", "duplex", "type", "pvid", "vlan_id"], "max_records": 5000},
    {"action_code": "get_irf", "name_zh": "IRF状态", "name_en": "IRF Status", "purpose": "IRF/堆叠成员采集", "risk": "low", "consumers": ["topology", "inspection"], "fields": ["member_id", "role", "priority", "cpu_mac", "description"], "max_records": 256},
    {"action_code": "get_uptime", "name_zh": "系统运行时间", "name_en": "System Uptime", "purpose": "设备运行时间采集", "risk": "low", "consumers": ["inspection", "monitoring"], "fields": ["uptime"], "max_records": 8},
    {"action_code": "get_arp_table", "name_zh": "ARP表", "name_en": "ARP Table", "purpose": "ARP 采集", "risk": "low", "consumers": ["ip_locator", "collection"], "fields": ["ip", "mac", "interface"], "max_records": 10000},
    {"action_code": "get_mac_table", "name_zh": "MAC表", "name_en": "MAC Table", "purpose": "MAC 采集", "risk": "low", "consumers": ["ip_locator", "collection"], "fields": ["mac", "vlan", "interface"], "max_records": 10000},
    {"action_code": "get_vlan_table", "name_zh": "VLAN", "name_en": "VLAN", "purpose": "VLAN 采集", "risk": "low", "consumers": ["collection", "inspection"], "fields": ["vlan", "name"], "optional_fields": ["status", "ports"], "max_records": 4096},
    {"action_code": "get_route_table", "name_zh": "路由表", "name_en": "Routing Table", "purpose": "路由采集", "risk": "low", "consumers": ["collection", "inspection"], "fields": ["prefix", "next_hop", "interface"], "max_records": 20000},
    {"action_code": "get_bgp_neighbors", "name_zh": "BGP邻居", "name_en": "BGP Neighbors", "purpose": "BGP 邻居采集", "risk": "low", "consumers": ["inspection"], "fields": ["neighbor", "asn", "state"], "max_records": 1000},
    {"action_code": "get_ospf_neighbors", "name_zh": "OSPF邻居", "name_en": "OSPF Neighbors", "purpose": "OSPF 邻居采集", "risk": "low", "consumers": ["inspection"], "fields": ["neighbor", "state", "interface"], "max_records": 1000},
    {"action_code": "get_isis_neighbors", "name_zh": "ISIS邻居", "name_en": "ISIS Neighbors", "purpose": "ISIS 邻居采集", "risk": "low", "consumers": ["topology", "inspection"], "fields": ["neighbor", "state", "interface", "system_id", "level"], "max_records": 1000},
    {"action_code": "get_stp", "name_zh": "STP状态", "name_en": "STP Status", "purpose": "二层生成树状态采集", "risk": "low", "consumers": ["topology", "inspection"], "fields": ["interface", "state", "role", "instance", "designated_bridge"], "max_records": 5000},
    {"action_code": "get_transceivers", "name_zh": "光模块状态", "name_en": "Transceiver Status", "purpose": "光模块采集", "risk": "low", "consumers": ["inspection"], "fields": ["interface"], "optional_fields": ["vendor", "serial", "ifIndex", "entityIndex", "rx_power_dbm", "tx_power_dbm", "temperature_c", "voltage_v", "bias_ma"], "field_types": {"interface": "string", "vendor": "string", "serial": "string", "ifIndex": "integer", "entityIndex": "integer", "rx_power_dbm": "number", "tx_power_dbm": "number", "temperature_c": "number", "voltage_v": "number", "bias_ma": "number"}, "max_records": 2000},
    {"action_code": "get_cpu", "name_zh": "CPU状态", "name_en": "CPU Status", "purpose": "CPU 健康度", "risk": "low", "consumers": ["inspection", "monitoring"], "fields": ["usage"], "max_records": 32},
    {"action_code": "get_memory", "name_zh": "内存状态", "name_en": "Memory Status", "purpose": "内存健康度", "risk": "low", "consumers": ["inspection", "monitoring"], "fields": ["usage", "total"], "max_records": 32},
    {"action_code": "get_fans", "name_zh": "风扇状态", "name_en": "Fan Status", "purpose": "风扇健康度", "risk": "low", "consumers": ["inspection"], "fields": ["name", "status"], "max_records": 128},
    {"action_code": "get_power", "name_zh": "电源状态", "name_en": "Power Status", "purpose": "电源健康度", "risk": "low", "consumers": ["inspection"], "fields": ["name", "status"], "max_records": 128},
    {"action_code": "get_temperature", "name_zh": "环境温度", "name_en": "Environment Temperature", "purpose": "温度健康度", "risk": "low", "consumers": ["inspection", "monitoring"], "fields": ["temperature"], "optional_fields": ["sensor", "status", "slot", "sensor_id", "lower", "warning", "alarm", "lower_limit", "warning_limit", "alarm_limit"], "max_records": 128},
    {"action_code": "get_clock", "name_zh": "系统时钟", "name_en": "System Clock", "purpose": "设备时间", "risk": "low", "consumers": ["inspection"], "fields": ["clock", "timezone"], "max_records": 8},
    {"action_code": "get_running_config", "name_zh": "运行配置", "name_en": "Running Configuration", "purpose": "配置备份和审计", "risk": "sensitive", "consumers": ["configuration", "inspection"], "fields": ["configuration"], "max_records": 1},
    {"action_code": "get_startup_config", "name_zh": "获取启动配置", "name_en": "Startup Configuration", "purpose": "启动配置备份和审计", "risk": "sensitive", "consumers": ["configuration", "inspection"], "fields": ["configuration"], "max_records": 1},
)
PARAMETERIZED_ACTION_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {"action_code": "get_route_table_vrf", "name_zh": "VRF 路由表", "name_en": "Get VRF Route Table", "purpose": "Collect routes in an explicit VRF", "risk": "low", "consumers": ["diagnostics", "collection"], "fields": ["prefix", "next_hop", "interface"], "optional_fields": ["vrf_name"], "field_types": {"prefix": "string", "next_hop": "string", "interface": "string", "vrf_name": "string"}, "parameters": {"vrf": "string"}, "max_records": 20000},
    {"action_code": "get_arp_table_vrf", "name_zh": "VRF ARP 表", "name_en": "Get VRF ARP Table", "purpose": "Collect ARP entries in an explicit VRF", "risk": "low", "consumers": ["diagnostics", "ip_locator", "collection"], "fields": ["ip", "mac", "interface"], "optional_fields": ["vlan", "vrf_name"], "field_types": {"ip": "string", "mac": "string", "interface": "string", "vlan": "integer", "vrf_name": "string"}, "parameters": {"vrf": "string"}, "max_records": 10000},
    {"action_code": "get_mac_table_vrf", "name_zh": "VRF MAC 表", "name_en": "Get VRF MAC Table", "purpose": "Collect MAC entries in an explicit VRF", "risk": "low", "consumers": ["diagnostics", "ip_locator", "collection"], "fields": ["mac", "vlan", "interface"], "optional_fields": ["type", "vrf_name"], "field_types": {"mac": "string", "vlan": "integer", "interface": "string", "type": "string", "vrf_name": "string"}, "parameters": {"vrf": "string"}, "max_records": 10000},
    {"action_code": "get_bgp_neighbors_vrf", "name_zh": "VRF BGP 邻居", "name_en": "Get VRF BGP Neighbors", "purpose": "Collect BGP peers in an explicit VRF", "risk": "low", "consumers": ["diagnostics", "inspection", "collection"], "fields": ["neighbor", "asn", "state"], "optional_fields": ["vrf_name", "uptime"], "field_types": {"neighbor": "string", "asn": "integer", "state": "string", "vrf_name": "string", "uptime": "string"}, "parameters": {"vrf": "string"}, "max_records": 1000},
    {"action_code": "get_bgp_routes", "name_zh": "BGP 路由表", "name_en": "Get BGP Routes", "purpose": "Collect the global BGP routing table", "risk": "low", "consumers": ["collection", "scheduler"], "fields": ["prefix", "next_hop", "metric", "as_path"], "optional_fields": ["local_pref", "weight", "origin", "is_best"], "field_types": {"prefix": "string", "next_hop": "string", "metric": "integer", "as_path": "string", "local_pref": "integer", "weight": "integer", "origin": "string", "is_best": "boolean"}, "max_records": 20000},
    {"action_code": "get_bgp_routes_vrf", "name_zh": "VRF BGP 路由表", "name_en": "Get VRF BGP Routes", "purpose": "Collect BGP routes in an explicit VRF", "risk": "low", "consumers": ["collection", "scheduler"], "fields": ["prefix", "next_hop", "metric", "as_path"], "optional_fields": ["local_pref", "weight", "origin", "is_best", "vrf_name"], "field_types": {"prefix": "string", "next_hop": "string", "metric": "integer", "as_path": "string", "local_pref": "integer", "weight": "integer", "origin": "string", "is_best": "boolean", "vrf_name": "string"}, "parameters": {"vrf": "string"}, "max_records": 20000},
)
RAW_OUTPUT_ACTION_CODES = frozenset({"get_clock", "get_running_config", "get_startup_config"})
ALLOW_EMPTY_RESULT_ACTION_CODES = frozenset({"get_bfd_sessions"})
DEFAULT_ACTION_DEVICE_TYPES = ["router", "switch", "firewall"]
SYSTEM_PROFILES: tuple[dict[str, Any], ...] = tuple(
    {"platform_code": c, "name_zh": zh, "name_en": en, "vendor": v, "connection_driver": d, "parser_platform": p}
    for c, zh, en, v, d, p in (
        ("cisco_ios", "Cisco IOS", "Cisco IOS", "Cisco", "cisco_ios", "cisco_ios"),
        ("cisco_xe", "Cisco IOS-XE", "Cisco IOS-XE", "Cisco", "cisco_xe", "cisco_xe"),
        ("cisco_nxos", "Cisco NX-OS", "Cisco NX-OS", "Cisco", "cisco_nxos", "cisco_nxos"),
        ("cisco_xr", "Cisco IOS-XR", "Cisco IOS-XR", "Cisco", "cisco_xr", "cisco_xr"),
        ("cisco_asa", "Cisco ASA", "Cisco ASA", "Cisco", "cisco_asa", "cisco_asa"),
        ("huawei_vrp", "Huawei VRP", "Huawei VRP", "Huawei", "huawei_vrp", "huawei_vrp"),
        ("huawei_yunshan", "华为 YunShan OS", "Huawei YunShan OS", "Huawei", "huawei_vrp", "huawei_yunshan"),
        ("huawei_vrp5", "华为 VRP V5", "Huawei VRP V5", "Huawei", "huawei_vrp", "huawei_vrp"),
        ("huawei_vrp8", "华为 VRP V8", "Huawei VRP V8", "Huawei", "huawei_vrp", "huawei_vrpv8"),
        ("huawei_vrp_unknown", "华为 VRP 未知版本", "Huawei VRP Unknown", "Huawei", "huawei_vrp", "huawei_vrp"),
        ("h3c_comware_v3", "华三 Comware V3", "H3C Comware V3", "H3C", "hp_comware", "h3c_comware"),
        ("hp_comware", "H3C Comware V5", "H3C Comware V5", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware", "H3C Comware V7", "H3C Comware V7", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware9", "H3C Comware V9", "H3C Comware V9", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware_v5", "华三 Comware V5", "H3C Comware V5", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware_v7", "华三 Comware V7", "H3C Comware V7", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware_v9", "华三 Comware V9", "H3C Comware V9", "H3C", "hp_comware", "h3c_comware"),
        ("h3c_comware_unknown", "华三 Comware 未知版本", "H3C Comware Unknown", "H3C", "hp_comware", "h3c_comware"),
        ("juniper_junos", "Juniper Junos", "Juniper Junos", "Juniper", "juniper_junos", "juniper_junos"),
        ("arista_eos", "Arista EOS", "Arista EOS", "Arista", "arista_eos", "arista_eos"),
        ("zte_5900_v6", "中兴 5900 V6", "ZTE 5900 V6", "ZTE", "zte_zxros", "zte_zxros"),
        ("zte_zsrv2_v3", "中兴 ZSRV2 V3", "ZTE ZSRV2 V3", "ZTE", "zte_zxros", "zte_zxros"),
        ("zte_zxros", "中兴 ZXROS", "ZTE ZXROS", "ZTE", "zte_zxros", "zte_zxros"),
        ("zte_rosng", "中兴 ROSng", "ZTE ROSng", "ZTE", "zte_zxros", "zte_zxros"),
        ("zte_os_unknown", "中兴 未知系统", "ZTE Unknown OS", "ZTE", "zte_zxros", "zte_zxros"),
        ("raisecom_ros", "瑞斯康达 ROS", "Raisecom ROS", "Raisecom", "raisecom_ros", "raisecom_ros"),
        ("ruijie_s6k_rgos12", "锐捷 S6K RGOS 12", "Ruijie S6K RGOS 12", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("ruijie_eg_rgos11", "锐捷 EG RGOS 11", "Ruijie EG RGOS 11", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("ruijie_rgos_v10", "锐捷 RGOS V10", "Ruijie RGOS V10", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("ruijie_rgos_v11", "锐捷 RGOS V11", "Ruijie RGOS V11", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("ruijie_rgos_v12", "锐捷 RGOS V12", "Ruijie RGOS V12", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("ruijie_rgos_unknown", "锐捷 RGOS 未知版本", "Ruijie RGOS Unknown", "Ruijie", "ruijie_os", "ruijie_rgos"),
        ("dptech_fw_s211", "迪普 FW S211", "DPtech FW S211", "DPtech", "dptech_ios", "dptech_ios"),
        ("dptech_conplat", "迪普 ConPlat", "DPtech ConPlat", "DPtech", "dptech_ios", "dptech_ios"),
        ("dptech_conplat_unknown", "迪普 ConPlat 未知系统", "DPtech ConPlat Unknown", "DPtech", "dptech_ios", "dptech_ios"),
        ("hillstone_stoneos", "山石 StoneOS", "Hillstone StoneOS", "Hillstone", "hillstone_stoneos", "hillstone_stoneos"),
        ("maipu_s3330_v9", "迈普 S3330 V9", "Maipu S3330 V9", "Maipu", "maipu", "maipu"),
        ("maipu_mypower_v6", "迈普 MyPower V6", "Maipu MyPower V6", "Maipu", "maipu", "maipu"),
        ("maipu_mypower_v8", "迈普 MyPower V8", "Maipu MyPower V8", "Maipu", "maipu", "maipu"),
        ("maipu_mypower_v9", "迈普 MyPower V9", "Maipu MyPower V9", "Maipu", "maipu", "maipu"),
        ("maipu_mypower_unknown", "迈普 MyPower 未知版本", "Maipu MyPower Unknown", "Maipu", "maipu", "maipu"),
    )
)
PLATFORM_ALIASES = {
    "cisco": "cisco_ios", "ios": "cisco_ios", "cisco_iosxe": "cisco_xe", "iosxe": "cisco_xe", "ios-xe": "cisco_xe",
    "nxos": "cisco_nxos", "nexus": "cisco_nxos", "cisco_iosxr": "cisco_xr", "iosxr": "cisco_xr", "ios-xr": "cisco_xr",
    "asa": "cisco_asa", "huawei": "huawei_vrp", "vrp": "huawei_vrp",
    "yunshan": "huawei_yunshan", "yunshanos": "huawei_yunshan", "yunshan os": "huawei_yunshan",
    "yunshan_os": "huawei_yunshan", "huawei_yunshan_os": "huawei_yunshan", "huawei yunshan os": "huawei_yunshan",
    "华为云杉": "huawei_yunshan", "华为 yunshan os（云杉）": "huawei_yunshan", "华为 yunshan os (云杉)": "huawei_yunshan",
    "huawei_vrpv8": "huawei_vrp", "h3c": "h3c_comware", "comware": "h3c_comware", "h3c_comware": "h3c_comware",
    "juniper": "juniper_junos", "junos": "juniper_junos", "arista": "arista_eos", "eos": "arista_eos",
    "zte": "zte_5900_v6", "zte_zxros": "zte_5900_v6", "ruijie": "ruijie_s6k_rgos12",
    "ruijie_os": "ruijie_s6k_rgos12", "ruijie_rgos": "ruijie_s6k_rgos12",
    "dptech": "dptech_fw_s211", "dptech_ios": "dptech_fw_s211", "maipu": "maipu_s3330_v9",
    "raisecom": "raisecom_ros", "瑞斯康达": "raisecom_ros",
    "hillstone": "hillstone_stoneos", "stoneos": "hillstone_stoneos", "山石": "hillstone_stoneos",
}
PLATFORM_CATALOG_METADATA: dict[str, dict[str, str]] = {
    code: {"catalog_vendor": v, "platform_family": f, "version": ver}
    for code, v, f, ver in (
        ("cisco_ios", "cisco", "cisco_ios", "common"), ("cisco_xe", "cisco", "cisco_xe", "common"),
        ("cisco_nxos", "cisco", "cisco_nxos", "common"), ("cisco_xr", "cisco", "cisco_xr", "common"),
        ("cisco_asa", "cisco", "cisco_asa", "common"),
        ("huawei_vrp", "huawei", "huawei_vrp", "v5"), ("huawei_yunshan", "huawei", "huawei_yunshan", "common"),
        ("huawei_vrp5", "huawei", "huawei_vrp", "v5"), ("huawei_vrp8", "huawei", "huawei_vrp", "v8"),
        ("huawei_vrp_unknown", "huawei", "huawei_vrp", "unknown"),
        ("h3c_comware_v3", "h3c", "h3c_comware", "v3"), ("hp_comware", "h3c", "h3c_comware", "v5"),
        ("h3c_comware", "h3c", "h3c_comware", "v7"), ("h3c_comware9", "h3c", "h3c_comware", "v9"),
        ("h3c_comware_v5", "h3c", "h3c_comware", "v5"), ("h3c_comware_v7", "h3c", "h3c_comware", "v7"),
        ("h3c_comware_v9", "h3c", "h3c_comware", "v9"), ("h3c_comware_unknown", "h3c", "h3c_comware", "unknown"),
        ("maipu_mypower_v6", "maipu", "maipu_mypower", "v6"), ("maipu_mypower_v8", "maipu", "maipu_mypower", "v8"),
        ("maipu_mypower_v9", "maipu", "maipu_mypower", "v9"), ("maipu_mypower_unknown", "maipu", "maipu_mypower", "unknown"),
        ("maipu_s3330_v9", "maipu", "maipu_mypower", "v9"),
        ("ruijie_rgos_v10", "ruijie", "ruijie_rgos", "v10"), ("ruijie_rgos_v11", "ruijie", "ruijie_rgos", "v11"),
        ("ruijie_rgos_v12", "ruijie", "ruijie_rgos", "v12"), ("ruijie_eg_rgos11", "ruijie", "ruijie_rgos", "v11"),
        ("ruijie_s6k_rgos12", "ruijie", "ruijie_rgos", "v12"), ("ruijie_rgos_unknown", "ruijie", "ruijie_rgos", "unknown"),
        ("zte_zxros", "zte", "zte_zxros", "common"), ("zte_5900_v6", "zte", "zte_zxros", "common"),
        ("zte_zsrv2_v3", "zte", "zte_rosng", "common"), ("zte_rosng", "zte", "zte_rosng", "common"),
        ("zte_os_unknown", "zte", "zte_os_unknown", "common"),
        ("dptech_fw_s211", "dptech", "dptech_conplat", "common"), ("dptech_conplat", "dptech", "dptech_conplat", "common"),
        ("dptech_conplat_unknown", "dptech", "dptech_conplat_unknown", "common"),
        ("hillstone_stoneos", "hillstone", "hillstone_stoneos", "common"),
    )
}
PLATFORM_FAMILY_ALIASES: dict[str, tuple[str, ...]] = {
    "huawei_vrp": ("huawei", "huawei_vrp"),
    "huawei_yunshan": ("huawei_yunshan",),
    "maipu_mypower": ("maipu", "maipu_mypower"),
    "ruijie_rgos": ("ruijie", "ruijie_os", "ruijie_rgos"),
    "dptech_conplat": ("dptech", "dptech_ios", "dptech_conplat"),
    "hillstone_stoneos": ("hillstone", "stoneos", "hillstone_stoneos"),
    "zte_zxros": ("zte", "zte_zxros"),
}
PLATFORM_ACTION_COMMANDS: dict[str, dict[str, str]] = {
    "cisco_ios": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors", "get_interface_brief": "show ip interface brief",
        "get_interfaces": "show interfaces", "get_ip_interfaces": "show ip interface", "get_link_aggregation": "show etherchannel summary",
        "get_arp_table": "show ip arp", "get_mac_table": "show mac address-table", "get_vlan_table": "show vlan brief",
        "get_route_table": "show ip route", "get_bgp_neighbors": "show ip bgp summary", "get_ospf_neighbors": "show ip ospf neighbor",
        "get_isis_neighbors": "show isis neighbors", "get_stp": "show spanning-tree", "get_cpu": "show processes cpu",
        "get_memory": "show processes memory", "get_fans": "show environment fan", "get_power": "show environment power",
        "get_temperature": "show environment temperature", "get_clock": "show clock", "get_running_config": "show running-config",
        "get_startup_config": "show startup-config",
        "get_route_table_vrf": "show ip route vrf {{vrf}}", "get_arp_table_vrf": "show ip arp vrf {{vrf}}",
        "get_mac_table_vrf": "show mac address-table vrf {{vrf}}", "get_bgp_neighbors_vrf": "show ip bgp vrf {{vrf}} summary",
        "get_bgp_routes": "show ip bgp", "get_bgp_routes_vrf": "show ip bgp vrf {{vrf}}",
    },
    "huawei_vrp": {
        "get_version": "display version", "get_lldp_neighbors": "display lldp neighbor brief", "get_interface_brief": "display interface brief",
        "get_interfaces": "display interface", "get_ip_interfaces": "display ip interface brief", "get_link_aggregation": "display eth-trunk",
        "get_arp_table": "display arp", "get_mac_table": "display mac-address", "get_vlan_table": "display vlan",
        "get_route_table": "display ip routing-table", "get_bgp_neighbors": "display bgp peer", "get_ospf_neighbors": "display ospf peer brief",
        "get_isis_neighbors": "display isis peer", "get_stp": "display stp brief", "get_cpu": "display cpu-usage",
        "get_memory": "display memory-usage", "get_fans": "dis fan", "get_power": "display power",
        "get_temperature": "display temperature", "get_clock": "display clock", "get_running_config": "display current-configuration",
        "get_startup_config": "display saved-configuration",
        "get_route_table_vrf": "display ip routing-table vpn-instance {{vrf}}", "get_arp_table_vrf": "display arp vpn-instance {{vrf}}",
        "get_mac_table_vrf": "display mac-address vpn-instance {{vrf}}", "get_bgp_neighbors_vrf": "display bgp vpnv4 vpn-instance {{vrf}} peer",
        "get_bgp_routes": "display bgp routing-table", "get_bgp_routes_vrf": "display bgp vpnv4 vpn-instance {{vrf}} routing-table",
    },
    "huawei_yunshan": {
        "get_version": "display version", "get_lldp_neighbors": "display lldp neighbor brief", "get_interface_brief": "display interface brief",
        "get_ip_interfaces": "display ip interface brief", "get_arp_table": "display arp", "get_mac_table": "display mac-address",
    },
    "h3c_comware": {
        "get_version": "display version", "get_lldp_neighbors": "display lldp neighbor-information list", "get_interface_brief": "display interface brief",
        "get_interfaces": "display interface", "get_ip_interfaces": "display ip interface brief", "get_link_aggregation": "display link-aggregation verbose",
        "get_bfd_sessions": "display bfd session", "get_ntp_status": "display ntp-service status", "get_logbuffer": "display logbuffer",
        "get_interface_description": "display interface brief description", "get_irf": "display irf", "get_uptime": "display version",
        "get_arp_table": "display arp all", "get_mac_table": "display mac-address", "get_vlan_table": "display vlan brief",
        "get_route_table": "display ip routing-table", "get_bgp_neighbors": "display bgp peer ipv4 unicast", "get_ospf_neighbors": "display ospf peer",
        "get_isis_neighbors": "display isis peer", "get_stp": "display stp brief", "get_cpu": "display cpu-usage",
        "get_memory": "display memory", "get_fans": "display fan", "get_power": "display power",
        "get_temperature": "display environment", "get_clock": "display clock", "get_running_config": "display current-configuration",
        "get_startup_config": "display saved-configuration",
        "get_route_table_vrf": "display ip routing-table vpn-instance {{vrf}}", "get_arp_table_vrf": "display arp vpn-instance {{vrf}}",
        "get_mac_table_vrf": "display mac-address vpn-instance {{vrf}}", "get_bgp_neighbors_vrf": "display bgp peer ipv4 vpn-instance {{vrf}}",
        "get_bgp_routes": "display bgp routing-table ipv4 unicast", "get_bgp_routes_vrf": "display bgp vpnv4 vpn-instance {{vrf}} routing-table",
    },
    "juniper_junos": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors detail", "get_interfaces": "show interfaces detail",
        "get_interface_brief": "show interfaces terse", "get_ip_interfaces": "show interfaces terse", "get_route_table": "show route",
        "get_isis_neighbors": "show isis adjacency", "get_stp": "show spanning-tree interface", "get_clock": "show system uptime",
        "get_running_config": "show configuration", "get_startup_config": "show configuration",
    },
    "arista_eos": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors detail", "get_interface_brief": "show ip interface brief",
        "get_interfaces": "show interfaces", "get_ip_interfaces": "show ip interface", "get_link_aggregation": "show port-channel summary",
        "get_arp_table": "show arp", "get_mac_table": "show mac address-table", "get_vlan_table": "show vlan",
        "get_route_table": "show ip route", "get_bgp_neighbors": "show ip bgp summary", "get_ospf_neighbors": "show ip ospf neighbor",
        "get_isis_neighbors": "show isis neighbors", "get_stp": "show spanning-tree", "get_cpu": "show processes top once",
        "get_memory": "show version", "get_clock": "show clock", "get_running_config": "show running-config",
        "get_startup_config": "show startup-config",
        "get_route_table_vrf": "show ip route vrf {{vrf}}", "get_arp_table_vrf": "show arp vrf {{vrf}}",
        "get_mac_table_vrf": "show mac address-table vrf {{vrf}}", "get_bgp_neighbors_vrf": "show ip bgp vrf {{vrf}} summary",
        "get_bgp_routes": "show ip bgp", "get_bgp_routes_vrf": "show ip bgp vrf {{vrf}}",
    },
    "ruijie_rgos": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors", "get_interface_brief": "show interface brief",
        "get_interfaces": "show interfaces", "get_ip_interfaces": "show ip interface brief", "get_arp_table": "show arp",
        "get_mac_table": "show mac address-table", "get_vlan_table": "show vlan", "get_route_table": "show ip route",
        "get_bgp_neighbors": "show ip bgp neighbors", "get_ospf_neighbors": "show ip ospf neighbor", "get_isis_neighbors": "show isis neighbors",
        "get_stp": "show spanning-tree", "get_cpu": "show cpu", "get_memory": "show memory", "get_fans": "show fan",
        "get_power": "show power", "get_temperature": "show temperature", "get_clock": "show clock",
        "get_running_config": "show running-config", "get_startup_config": "show startup-config",
        "get_bgp_routes": "show ip bgp", "get_bgp_routes_vrf": "show ip bgp vrf {{vrf}}",
    },
    "zte_zxros": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbor", "get_interface_brief": "show interface brief",
        "get_ip_interfaces": "show ip interface brief", "get_arp_table": "show arp", "get_mac_table": "show mac table",
        "get_route_table": "show ip forwarding route", "get_bgp_neighbors": "show ip bgp neighbors", "get_ospf_neighbors": "show ip ospf neighbor",
        "get_isis_neighbors": "show isis neighbors", "get_stp": "show spanning-tree", "get_fans": "show fan",
        "get_power": "show power", "get_temperature": "show temperature detail", "get_clock": "show clock",
        "get_running_config": "show running-config", "get_startup_config": "show startup-config",
    },
    "raisecom_ros": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp remote", "get_interface_brief": "show interface brief",
        "get_interfaces": "show interface", "get_ip_interfaces": "show ip interface brief", "get_arp_table": "show arp",
        "get_vlan_table": "show vlan", "get_route_table": "show ip route", "get_stp": "show spanning-tree",
        "get_clock": "show clock", "get_running_config": "show running-config", "get_startup_config": "show startup-config",
    },
    "dptech_ios": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors", "get_interface_brief": "show interface status",
        "get_ip_interfaces": "show ip interface brief", "get_arp_table": "show arp all", "get_mac_table": "show mac-address-table",
        "get_vlan_table": "show vlan", "get_route_table": "show ip route", "get_stp": "show spanning-tree",
        "get_cpu": "show cpu-usage", "get_memory": "show memory", "get_temperature": "show environment",
        "get_ntp_status": "show ntp status", "get_bfd_sessions": "show bfd session", "get_logbuffer": "show logging operlog recent",
        "get_interface_description": "show ip interface brief", "get_clock": "show clock", "get_uptime": "show version",
        "get_running_config": "show running-config", "get_startup_config": "display saved-configuration",
    },
    "maipu": {
        "get_version": "show version", "get_lldp_neighbors": "show lldp neighbors", "get_interface_brief": "show interface brief",
        "get_ip_interfaces": "show ip interface brief", "get_arp_table": "show arp", "get_mac_table": "show mac address all",
        "get_vlan_table": "show vlan", "get_route_table": "show ip route", "get_bgp_neighbors": "show ip bgp summary",
        "get_ospf_neighbors": "show ip ospf neighbor", "get_isis_neighbors": "show isis neighbors", "get_stp": "show spanning-tree",
        "get_cpu": "show cpu monitor", "get_memory": "show memory utilization", "get_fans": "show system fan",
        "get_power": "show system power", "get_clock": "show clock", "get_running_config": "show running-config",
        "get_startup_config": "show startup-config",
    },
    "hillstone_stoneos": {"get_running_config": "show configuration", "get_startup_config": "show configuration startup"},
}
PLATFORM_ACTION_COMMANDS["huawei_vrpv8"] = {**PLATFORM_ACTION_COMMANDS["huawei_vrp"], "get_fans": "display fan"}
_HP_COMWARE_CMDS = {
    **PLATFORM_ACTION_COMMANDS["h3c_comware"],
    "get_arp_table": "display arp all", "get_bgp_neighbors": "display bgp peer", "get_bgp_routes": "display bgp routing-table",
}
_H3C_V7_CMDS = {**PLATFORM_ACTION_COMMANDS["h3c_comware"], "get_bgp_routes": "display bgp routing-table ipv4"}
_H3C_V9_CMDS = {**_H3C_V7_CMDS, "get_bgp_routes_vrf": "display bgp routing-table ipv4 vpn-instance {{vrf}}"}
_RUIJIE_STP_CMDS = {**PLATFORM_ACTION_COMMANDS["ruijie_rgos"], "get_stp": "show spanning-tree summary"}
PROFILE_ACTION_COMMANDS: dict[str, dict[str, str]] = {
    "h3c_comware": dict(_H3C_V7_CMDS),
    "hp_comware": dict(_HP_COMWARE_CMDS),
    "h3c_comware_v5": dict(_HP_COMWARE_CMDS),
    "h3c_comware_v3": dict(_HP_COMWARE_CMDS),
    "h3c_comware_v9": dict(_H3C_V9_CMDS),
    "h3c_comware9": dict(_H3C_V9_CMDS),
    "h3c_comware_v7": {**_H3C_V7_CMDS, "get_bgp_routes_vrf": "display bgp routing-table ipv4 unicast vpn-instance {{vrf}}"},
    "ruijie_rgos_v12": dict(_RUIJIE_STP_CMDS),
    "ruijie_rgos_v11": dict(_RUIJIE_STP_CMDS),
}
PLATFORM_ACTION_COMMANDS["cisco_xe"] = dict(PLATFORM_ACTION_COMMANDS["cisco_ios"])
PLATFORM_ACTION_COMMANDS["cisco_nxos"] = {
    **PLATFORM_ACTION_COMMANDS["cisco_ios"],
    "get_interface_brief": "show interface brief",
    "get_link_aggregation": "show port-channel summary",
    "get_cpu": "show system resources",
    "get_memory": "show system resources",
}
PLATFORM_ACTION_COMMANDS["cisco_xr"] = dict(PLATFORM_ACTION_COMMANDS["cisco_ios"])
PLATFORM_ACTION_COMMANDS["cisco_asa"] = dict(PLATFORM_ACTION_COMMANDS["cisco_ios"])
_SENSITIVE_OUTPUT_PATTERNS = (
    re.compile(r"(\b(?:password|passwd|secret|community(?:\s+name)?|token|api[-_ ]?key|private[-_ ]?key)\s*[:=]?\s*)([^\s,;]+)", re.IGNORECASE),
    re.compile(r"(\bsnmp-server\s+community\s+)([^\s]+)", re.IGNORECASE),
    re.compile(r"(\bauthorization\s+key\s+)([^\s]+)", re.IGNORECASE),
)
_ACTION_PARAMETER_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
_ACTION_PARAMETER_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
_ALLOWED_COMMAND_PREFIXES_BY_DRIVER = {
    "juniper_junos": {"show"},
    **{d: {"show", "get"} for d in ("cisco_ios", "cisco_xe", "cisco_nxos", "cisco_xr", "cisco_asa", "arista_eos", "zte_zxros", "ruijie_os", "dptech_ios", "hillstone_stoneos", "maipu")},
    **{d: {"display", "dis", "show", "get"} for d in ("huawei_vrp", "hp_comware")},
    **{d: {"show", "display", "get"} for d in ("netmiko", "scrapli", "mock")},
}
_ACTION_PARAMETER_ALLOWLIST = {
    "get_route_table": {"target", "vrf"}, "get_arp_table": {"target", "vrf"},
    "get_mac_table": {"target", "mac", "vrf"}, "get_bgp_neighbors": {"vrf"},
    "get_route_table_vrf": {"vrf"}, "get_arp_table_vrf": {"vrf"},
    "get_mac_table_vrf": {"vrf"}, "get_bgp_neighbors_vrf": {"vrf"}, "get_bgp_routes_vrf": {"vrf"},
}
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "vendor": ("vendor", "vendor_name", "manufacturer", "manufacturer_name"),
    "model": ("model", "model_name", "product_model", "device"),
    "version": ("version", "software_version", "version_string", "release"),
    "interface": ("interface", "interface_name", "intf", "port", "port_name", "destination_port"),
    "local_interface": ("local_interface", "local_intf", "local_port", "local_port_name", "interface"),
    "remote_interface": ("remote_interface", "remote_intf", "remote_port", "neighbor_interface"),
    "remote_device": ("remote_device", "remote_hostname", "remote_system_name", "neighbor", "neighbor_name", "system_name"),
    "admin_status": ("admin_status", "admin_state", "admin", "link", "phy"),
    "oper_status": ("oper_status", "oper_state", "line_protocol", "protocol_status", "protocol", "proto", "operate_status"),
    "status": ("status", "state", "health", "phy_status"),
    "ip_address": ("ip_address", "ip_addr", "ipv4_address", "primary_ip", "main_ip", "address"),
    "prefix_length": ("prefix_length", "prefix_len", "mask_length"),
    "mac_address": ("mac_address", "mac_addr", "hardware_address", "mac"),
    "description": ("description", "desc", "interface_description"),
    "speed": ("speed", "bandwidth", "link_speed"),
    "group": ("group", "bundle", "aggregation_group", "aggregate_interface", "trunk"),
    "member": ("member", "member_interface", "member_port", "ports", "interface"),
    "ip": ("ip", "ip_address", "ip_addr", "address"),
    "mac": ("mac", "mac_address", "mac_addr", "hardware_address", "destination_address"),
    "vlan": ("vlan", "vlan_id", "vlanid"),
    "name": ("name", "interface_name", "sensor_name", "module", "fan_id", "power_id", "device_id", "vlan_name"),
    "prefix": ("prefix", "network", "destination", "route"),
    "usage": ("usage", "cpu_5_sec", "system_cpu", "dataplane_cpu", "used_rate", "memory_using_percentage", "memory_using_pct"),
    "total": ("total", "total_kb", "total_bytes", "system_total_memory", "total_memory_mb"),
    "next_hop": ("next_hop", "nexthop", "next_hop_ip", "gateway"),
    "neighbor": ("neighbor", "neighbor_id", "peer", "peer_address", "system_id"),
    "asn": ("asn", "remote_as", "remote_asn", "peer_as"),
    "state": ("state", "status", "peer_state", "session_state"),
    "clock": ("clock", "time", "current_time"),
    "timezone": ("timezone", "time_zone", "tz"),
    "configuration": ("configuration", "config", "running_config", "output"),
}
_H3C_CODES = {"h3c", "comware", "h3c_comware", "h3c_comware_v3", "h3c_comware_v5", "h3c_comware_v7", "h3c_comware_v9"}
_CONN_OPTION_KEYS = ("conn_timeout", "timeout", "banner_timeout", "auth_timeout", "blocking_timeout", "session_timeout", "read_timeout", "command_read_timeout")
_PROFILE_SELECT_SQL = """SELECT p.*, r.release_number AS current_release_number, r.checksum AS current_release_checksum,
                       r.status AS current_release_status, r.validation_status AS current_release_validation_status,
                       (SELECT COUNT(*) FROM platform_release_actions ra WHERE ra.release_id = p.current_release_id) AS current_action_count,
                       COALESCE(device_stats.bound_device_count, 0) AS bound_device_count,
                       COALESCE(device_stats.online_device_count, 0) AS online_device_count
                FROM platform_profiles p LEFT JOIN platform_releases r ON r.id = p.current_release_id"""

class PlatformRegistryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

@contextmanager
def _db_conn():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True)

def _checksum(value: Any) -> str:
    return hashlib.sha256((value if isinstance(value, str) else _json(value)).encode("utf-8")).hexdigest()

def _row_dict(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None

def iter_action_definitions() -> tuple[dict[str, Any], ...]:
    items: list[dict[str, Any]] = []
    for item in ACTION_DEFINITIONS + PARAMETERIZED_ACTION_DEFINITIONS:
        fields = [str(f) for f in item.get("fields") or []]
        optional = [str(f) for f in item.get("optional_fields") or []]
        field_types = dict(item.get("field_types") or {})
        for f in fields + optional:
            field_types.setdefault(f, "string")
        items.append({
            **item,
            "device_types": list(item.get("device_types") or DEFAULT_ACTION_DEVICE_TYPES),
            "fields": fields, "optional_fields": optional, "field_types": field_types,
            "parameters": dict(item.get("parameters") or {}),
            "timeout_seconds": int(item.get("timeout_seconds") or 30),
            "raw_output_retention_days": int(item.get("raw_output_retention_days") or 1),
            "failure_output_retention_days": int(item.get("failure_output_retention_days") or 7),
        })
    return tuple(items)

def list_platform_vendor_names(conn=None) -> list[str]:
    owns = conn is None
    connection = get_db_connection() if owns else conn
    vendors: dict[str, str] = {}
    try:
        values = [str(p.get("vendor") or "").strip() for p in SYSTEM_PROFILES]
        rows = connection.execute(
            "SELECT DISTINCT TRIM(vendor) AS vendor FROM platform_profiles "
            "WHERE COALESCE(UPPER(status), 'ACTIVE') <> 'ARCHIVED' AND TRIM(COALESCE(vendor, '')) <> ''"
        ).fetchall()
        values.extend(str((r[0] if isinstance(r, tuple) else r["vendor"]) or "").strip() for r in rows)
        for v in values:
            if v:
                vendors.setdefault(v.casefold(), v)
        return sorted(vendors.values(), key=str.casefold)
    finally:
        if owns:
            connection.close()

def _with_platform_catalog_metadata(profile: dict[str, Any]) -> dict[str, Any]:
    code = str(profile.get("platform_code") or "").strip().lower()
    meta = PLATFORM_CATALOG_METADATA.get(code)
    if meta:
        return {**profile, **meta}
    return {
        **profile,
        "catalog_vendor": str(profile.get("vendor") or "").strip().lower(),
        "platform_family": str(profile.get("parser_platform") or code).strip().lower(),
        "version": "common",
    }

def get_profile_action_commands(profile: dict[str, Any]) -> dict[str, str]:
    code = str(profile.get("platform_code") or "").strip().lower()
    if code in PROFILE_ACTION_COMMANDS:
        return dict(PROFILE_ACTION_COMMANDS[code])
    return dict(PLATFORM_ACTION_COMMANDS.get(str(profile.get("parser_platform") or "").strip().lower(), {}))

def _validate_action_parameter_contract(action_code: str, command: str) -> None:
    placeholders = set(_ACTION_PARAMETER_RE.findall(str(command or "")))
    unknown = sorted(placeholders - _ACTION_PARAMETER_ALLOWLIST.get(action_code, set()))
    if unknown:
        raise PlatformRegistryError("UNSUPPORTED_ACTION_PARAMETERS", f"Action {action_code} does not declare parameter(s): {', '.join(unknown)}")

def redact_raw_output(output: str) -> str:
    redacted = str(output or "")
    for pattern in _SENSITIVE_OUTPUT_PATTERNS:
        redacted = pattern.sub(r"\1<redacted>", redacted)
    return redacted

def normalize_platform_code(value: str) -> str:
    code = str(value or "").strip().lower()
    return PLATFORM_ALIASES.get(code, code)

def platform_vendors_match(device_vendor: Any, profile_vendor: Any) -> bool:
    dv = str(device_vendor or "").strip()
    if not dv or dv.lower() == "other":
        return True
    pv = str(profile_vendor or "").strip()
    if not pv:
        return False
    from services.config_vendor_platform_service import canonical_vendor
    norm = lambda v: re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", canonical_vendor(v).lower())
    return norm(dv) == norm(pv)

def platform_codes_match(device_platform: Any, profile_platform: Any, parser_platform: Any = None) -> bool:
    device_code = str(device_platform or "").strip().lower()
    profile_code = str(profile_platform or "").strip().lower()
    parser_code = str(parser_platform or "").strip().lower()
    if not device_code or not (profile_code or parser_code):
        return False
    profile_parser_codes = { str(i.get("platform_code") or "").strip().lower(): str(i.get("parser_platform") or "").strip().lower()  for i in SYSTEM_PROFILES}
    vals = [v for v in (profile_code, parser_code) if v]
    candidates = {normalize_platform_code(v) for v in vals}
    for v in vals:
        meta = PLATFORM_CATALOG_METADATA.get(v)
        family = str(meta.get("platform_family") or "").strip().lower() if meta else ""
        if family:
            candidates.add(family)
            candidates.update(PLATFORM_FAMILY_ALIASES.get(family, ()))
            if family.endswith("_unknown"):
                candidates.add(family[:-8])
        candidates.add(profile_parser_codes.get(v, v))
    if device_code in _H3C_CODES:
        device_code = "h3c_comware"
    candidates = {"h3c_comware" if v in _H3C_CODES else v for v in candidates}
    return device_code in candidates or normalize_platform_code(device_code) in candidates

def validate_platform_code(value: str) -> str:
    code = str(value or "").strip().lower()
    if not PLATFORM_CODE_RE.fullmatch(code):
        raise PlatformRegistryError("INVALID_PLATFORM_CODE", "platform_code must match ^[a-z][a-z0-9_]{2,63}$")
    return code

def validate_template_code(value: str) -> str:
    code = str(value or "").strip().upper()
    if not TEMPLATE_CODE_RE.fullmatch(code):
        raise PlatformRegistryError("INVALID_TEMPLATE_CODE", "template_code must match ^[A-Z][A-Z0-9_]{0,63}$")
    return code

def is_safe_read_command(command: str, connection_driver: str) -> bool:
    cmd = str(command or "").strip()
    if not cmd or any(tok in cmd for tok in ("\n", "\r", ";", "&&", "||", "|")) or re.search(r"[<>`$]", cmd):
        return False
    return cmd.split(None, 1)[0].lower() in _ALLOWED_COMMAND_PREFIXES_BY_DRIVER.get(connection_driver, {"show", "display", "get"})

def _render_action_command(command: str, parameters: dict[str, Any] | None = None) -> str:
    template = str(command or "").strip()
    supplied = parameters or {}
    if not isinstance(supplied, dict):
        raise PlatformRegistryError("INVALID_ACTION_PARAMETERS", "Action parameters must be an object")
    if len(supplied) > 16:
        raise PlatformRegistryError("INVALID_ACTION_PARAMETERS", "Too many action parameters")
    placeholders = set(_ACTION_PARAMETER_RE.findall(template))
    unknown = sorted(str(k) for k in supplied if str(k) not in placeholders)
    if unknown:
        raise PlatformRegistryError("UNSUPPORTED_ACTION_PARAMETERS", f"Unsupported action parameters: {', '.join(unknown)}")
    missing = sorted(placeholders - {str(k) for k in supplied})
    if missing:
        raise PlatformRegistryError("MISSING_ACTION_PARAMETERS", f"Missing action parameters: {', '.join(missing)}")
    rendered = template
    for key in placeholders:
        val = supplied.get(key)
        if isinstance(val, bool) or val is None:
            raise PlatformRegistryError("INVALID_ACTION_PARAMETERS", f"Action parameter {key} must be a scalar token")
        token = str(val).strip()
        if not _ACTION_PARAMETER_VALUE_RE.fullmatch(token):
            raise PlatformRegistryError("INVALID_ACTION_PARAMETERS", f"Action parameter {key} contains unsafe characters")
        rendered = re.sub(r"\{\{\s*" + re.escape(key) + r"\s*\}\}", token, rendered)
    return rendered

def _authorize_action_device(user: dict[str, Any], device: dict[str, Any]) -> None:
    from core.rbac import authorize_resource, is_global_administrator
    user_tenant = str(user.get("tenant_id") or "").strip()
    device_tenant = str(device.get("tenant_id") or "").strip()
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user) and (not user_tenant or not device_tenant or user_tenant != device_tenant):
        raise PlatformRegistryError("DEVICE_SCOPE_DENIED", "Device is outside the current tenant scope or has no tenant assignment", status_code=403)
    if not authorize_resource(user, "command", "execute", tenant_id=device_tenant or None, site_id=device.get("site_id") or device.get("site"), device_group_id=device.get("device_group_id")):
        raise PlatformRegistryError("DEVICE_SCOPE_DENIED", "Device is outside the current resource scope", status_code=403)

def _enable_secret_for_action(user: dict[str, Any], device: dict[str, Any], secret: str) -> str:
    if not secret:
        return ""
    if user.get("_trusted_service_identity") == "collector":
        return secret
    from core.rbac import authorize_resource
    ok = authorize_resource(
        user, "credential", "use",
        tenant_id=str(device.get("tenant_id") or "").strip() or None,
        site_id=device.get("site_id") or device.get("site"),
        device_group_id=device.get("device_group_id"),
    )
    return secret if ok else ""

def _prepare_driver_device(device: dict[str, Any], user: dict[str, Any], connection_options: dict[str, Any] | None = None) -> str:
    from services.vault_service import resolve_collector_credentials
    ssh_creds = resolve_collector_credentials(device, ssh_role="normal")["ssh"]
    device["username"] = ssh_creds["username"] or ""
    device["password"] = ssh_creds["password"] or ""
    device["enable_password"] = _enable_secret_for_action(user, device, ssh_creds["enable_password"] or "")
    driver_type = CONNECTION_DRIVER_TO_IMPLEMENTATION.get(device.get("connection_driver"), device.get("connection_driver"))
    device["driver_type"] = driver_type
    device["platform"] = device.get("connection_driver") or device.get("platform")
    if connection_options:
        for key in _CONN_OPTION_KEYS:
            if connection_options.get(key) is not None:
                device[key] = int(connection_options[key])
    return driver_type

class PlatformActionSession:
    """Hold one read-only driver context for several registry actions."""
    def __init__(self, device_id: str, user: dict[str, Any], driver_factory=None, *, ssh_capacity_class: str = 'network_ssh'):
        if ssh_capacity_class not in {'network_ssh', 'cmdb_cli'}:
            raise ValueError('Unknown SSH capacity class')
        self.device_id = str(device_id)
        self.user = user or {}
        self.driver_factory = driver_factory
        self._ssh_capacity_class = ssh_capacity_class
        self._driver = None
        self._release_id = self._connection_driver = self._parser_platform = ''
    def __enter__(self):
        with _db_conn() as conn:
            try:
                device = _row_dict(conn.execute(
                    """SELECT d.*, p.platform_code, p.connection_driver, p.parser_platform,
                              p.current_release_id, r.release_number
                       FROM devices d
                       LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id
                       LEFT JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
                       WHERE d.id = ?""",
                    (self.device_id,),
                ).fetchone())
                if not device:
                    raise PlatformRegistryError("DEVICE_NOT_FOUND", "Device not found", status_code=404)
                _authorize_action_device(self.user, device)
                if not str(device.get("platform_profile_id") or "").strip() and str(device.get("platform") or "").strip():
                    norm_code = normalize_platform_code(device.get("platform"))
                    fallback_prof = _row_dict(conn.execute(
                        """SELECT p.id AS profile_id, p.platform_code, p.connection_driver, p.parser_platform,
                                  p.current_release_id, r.release_number
                           FROM platform_profiles p
                           JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
                           WHERE LOWER(p.platform_code) IN (?, ?)
                           ORDER BY CASE WHEN p.id LIKE 'system-profile-%' THEN 0 ELSE 1 END, p.id
                           LIMIT 1""",
                        (str(device.get("platform")).strip().lower(), norm_code),
                    ).fetchone())
                    if fallback_prof:
                        device["platform_profile_id"] = fallback_prof["profile_id"]
                        device["platform_code"] = fallback_prof["platform_code"]
                        device["connection_driver"] = fallback_prof["connection_driver"]
                        device["parser_platform"] = fallback_prof["parser_platform"]
                        device["current_release_id"] = fallback_prof["current_release_id"]
                        device["release_number"] = fallback_prof["release_number"]
                        if not device.get("platform_locked"):
                            conn.execute(
                                "UPDATE devices SET platform_profile_id = ? WHERE id = ? AND (platform_profile_id IS NULL OR platform_profile_id = '')",
                                (fallback_prof["profile_id"], self.device_id),
                            )
                            conn.commit()
                if not platform_codes_match(device.get("platform"), device.get("platform_code"), device.get("parser_platform")):
                    raise PlatformRegistryError("PLATFORM_PROFILE_MISMATCH", "Device platform does not match its bound platform Profile", status_code=409)
                if not device.get("current_release_id") or not device.get("release_number"):
                    raise PlatformRegistryError("NO_PUBLISHED_RELEASE", "Device has no published platform release")
                driver_type = _prepare_driver_device(device, self.user)
                if self.driver_factory is None:
                    from drivers.factory import DriverFactory
                    self.driver_factory = DriverFactory
                if self._ssh_capacity_class != 'network_ssh':
                    device['_ssh_capacity_class'] = self._ssh_capacity_class
                self._driver = self.driver_factory.get_driver(driver_type, device)
                try:
                    self._driver.__enter__()
                except Exception as exc:
                    try:
                        self._driver.__exit__(type(exc), exc, exc.__traceback__)
                    finally:
                        self._driver = None
                    raise
                self._release_id = str(device.get("current_release_id") or "")
                self._connection_driver = str(device.get("connection_driver") or "")
                self._parser_platform = str(device.get("parser_platform") or "")
                return self
            except Exception:
                conn.rollback()
                raise
    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._driver is not None:
            try:
                return self._driver.__exit__(exc_type, exc_val, exc_tb)
            finally:
                self._driver = None
        return None
    def matches(self, device: dict[str, Any]) -> bool:
        return (
            str(device.get("current_release_id") or "") == self._release_id
            and str(device.get("connection_driver") or "") == self._connection_driver
            and str(device.get("parser_platform") or "") == self._parser_platform
        )
    def send_command(self, command: str):
        if self._driver is None:
            raise PlatformRegistryError("ACTION_SESSION_CLOSED", "Platform action session is closed")
        return self._driver.send_command(command)

def _profile_scope_clause(user: dict[str, Any]) -> tuple[str, list[Any]]:
    from core.rbac import is_global_administrator
    if is_global_administrator(user):
        return "", []
    tenant_id = tenant_scope_for_user(user)
    return ("AND (p.tenant_id IS NULL OR p.tenant_id = ?)", [tenant_id]) if tenant_id else ("", [])

def _device_scope_filter(conn, user: dict[str, Any], *, action: str = "view") -> tuple[str, tuple[Any, ...]]:
    from core.rbac import is_global_administrator, resource_action_allowed
    if not resource_action_allowed(user, "asset", action):
        return "1 = 0", ()
    if is_global_administrator(user):
        return "", ()
    user_id = str(user.get("id") or user.get("user_id") or "").strip()
    rows = conn.execute(
        "SELECT scope_type, scope_id, actions_json FROM user_resource_scopes WHERE user_id = ? AND resource_type IN ('asset', '*')",
        (user_id,),
    ).fetchall() if user_id else []
    restricted = str(user.get("scope_mode") or "legacy") == "restricted"
    tenant_id = tenant_scope_for_user(user)
    clauses, params = ([], [])
    if tenant_id and TENANT_ISOLATION_ENABLED:
        clauses.append("d.tenant_id = ?")
        params.append(tenant_id)
    if not rows:
        return (" AND ".join(clauses), tuple(params)) if not restricted else ("1 = 0", ())
    norm_act = str(action or "view").strip().lower()
    site_ids: set[str] = set()
    group_ids: set[str] = set()
    for row in rows:
        try:
            actions = {str(v).strip().lower() for v in json.loads(row["actions_json"] or "[]")}
        except (TypeError, ValueError):
            continue
        if not ("*" in actions or norm_act in actions or (norm_act == "view" and "read" in actions) or (norm_act == "read" and "view" in actions)):
            continue
        st, sid = str(row["scope_type"] or "").strip().lower(), str(row["scope_id"] or "").strip()
        if st == "global" or (st == "tenant" and ((not TENANT_ISOLATION_ENABLED and sid) or (tenant_id and sid == tenant_id))):
            return (" AND ".join(clauses), tuple(params))
        if st == "site" and sid:
            site_ids.add(sid)
        elif st == "device_group" and sid:
            group_ids.add(sid)
    scoped_clauses, scoped_params = [], []
    if site_ids:
        sites = sorted(site_ids)
        marks = ",".join("?" for _ in sites)
        scoped_clauses.append(
            f"(NULLIF(d.site_id, '') IN ({marks}) OR NULLIF(d.site, '') IN ({marks}) "
            f"OR EXISTS (SELECT 1 FROM physical_assets scope_asset WHERE scope_asset.id = d.asset_id AND scope_asset.site_id IN ({marks})))"
        )
        scoped_params.extend(sites * 3)
    if group_ids:
        groups = sorted(group_ids)
        scoped_clauses.append(f"d.device_group_id IN ({','.join('?' for _ in groups)})")
        scoped_params.extend(groups)
    if not scoped_clauses:
        return "1 = 0", ()
    clauses.append(f"({' OR '.join(scoped_clauses)})")
    params.extend(scoped_params)
    return (" AND ".join(clauses), tuple(params))

def _device_stats_join(conn, user: dict[str, Any]) -> tuple[str, list[Any]]:
    sql, params = _device_scope_filter(conn, user, action="view")
    where = f"WHERE {sql}" if sql else ""
    return (
        f"LEFT JOIN (SELECT d.platform_profile_id, COUNT(*) AS bound_device_count, "
        f"SUM(CASE WHEN LOWER(COALESCE(d.status, '')) IN ('online', 'active', 'up') THEN 1 ELSE 0 END) AS online_device_count "
        f"FROM devices d {where} GROUP BY d.platform_profile_id) device_stats ON device_stats.platform_profile_id = p.id",
        list(params),
    )

def _authorize_profile_action(user: dict[str, Any], profile: dict[str, Any], action: str = "view") -> None:
    from core.rbac import authorize_resource
    if not authorize_resource(user, "platform", action, tenant_id=profile.get("tenant_id")):
        raise PlatformRegistryError("PLATFORM_SCOPE_DENIED", "Platform action is outside the current role or resource scope", status_code=403)

def _assert_profile_access(conn, profile_id: str, user: dict[str, Any]) -> dict[str, Any]:
    profile = _row_dict(conn.execute("SELECT * FROM platform_profiles WHERE id = ?", (profile_id,)).fetchone())
    if not profile:
        raise PlatformRegistryError("PLATFORM_NOT_FOUND", "Platform profile not found", status_code=404)
    from core.rbac import is_global_administrator
    if TENANT_ISOLATION_ENABLED and profile.get("tenant_id") and str(profile["tenant_id"]) != tenant_scope_for_user(user) and not is_global_administrator(user):
        raise PlatformRegistryError("PLATFORM_SCOPE_DENIED", "Platform profile is outside the current tenant scope", status_code=403)
    _authorize_profile_action(user, profile, "view")
    return profile

def _assert_profile_active(profile: dict[str, Any]) -> None:
    if str(profile.get("status") or "ACTIVE").upper() == "ARCHIVED":
        raise PlatformRegistryError("PROFILE_ARCHIVED", "Archived platform profiles cannot be changed", status_code=409)

def _assert_profile_writable(profile: dict[str, Any]) -> None:
    _assert_profile_active(profile)
    if str(profile.get("source") or "CUSTOM").upper() == "SYSTEM":
        raise PlatformRegistryError("SYSTEM_PROFILE_READ_ONLY", "System platform profiles are read-only", status_code=403)

def _profile_bound_device_count(conn, profile_id: str) -> int:
    row = conn.execute("SELECT COUNT(*) AS count FROM devices WHERE platform_profile_id = ?", (profile_id,)).fetchone()
    return int(row["count"] if row else 0)

def _lock_profile_for_write(conn, profile_id: str) -> None:
    import database as _database
    if _database._USE_PG:
        conn.execute("SELECT id FROM platform_profiles WHERE id = ? FOR UPDATE", (profile_id,)).fetchone()
    else:
        conn.execute("BEGIN IMMEDIATE")

def _insert_release_audit(conn, release_id: str, event_type: str, user: dict[str, Any], metadata: dict[str, Any], now: str) -> None:
    conn.execute(
        "INSERT INTO platform_release_audit_logs (id, release_id, event_type, actor_id, actor_username, metadata_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), str(release_id), event_type, user.get("id"), user.get("username"), _json(metadata), now),
    )

def _find_published_release(conn, profile_id: str, current_release_id: str = "", *, cols: str = "id"):
    cid = str(current_release_id or "").strip()
    if cid:
        row = conn.execute(f"SELECT {cols} FROM platform_releases WHERE id = ? AND profile_id = ? AND status = 'PUBLISHED'", (cid, profile_id)).fetchone()
        if row:
            return row
    return conn.execute( f"SELECT {cols} FROM platform_releases WHERE profile_id = ? AND status = 'PUBLISHED' ORDER BY release_number DESC LIMIT 1",  (profile_id,),).fetchone()

def _copy_release_actions(conn, source_actions, target_release_id: str, now: str) -> None:
    for action in source_actions:
        conn.execute(
            "INSERT INTO platform_release_actions (id, release_id, action_code, command, field_contract_json, command_checksum, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), target_release_id, action["action_code"], action["command"], action["field_contract_json"], action["command_checksum"], now, now),
        )

def ensure_missing_system_profiles(conn) -> int:
    """Idempotently seed any newly added SYSTEM_PROFILES into an existing database."""
    try:
        existing_rows = conn.execute(
            "SELECT platform_code FROM platform_profiles WHERE source = 'SYSTEM' AND tenant_id IS NULL"
        ).fetchall()
    except Exception:
        return 0
    existing_codes = {str((_row_dict(r) or {}).get("platform_code") or "").strip().lower() for r in existing_rows}
    missing = [p for p in SYSTEM_PROFILES if str(p["platform_code"]).strip().lower() not in existing_codes]
    if not missing:
        return 0
    now = _now()
    inserted = 0
    try:
        for spec in missing:
            code = str(spec["platform_code"]).strip().lower()
            profile_id = f"system-profile-{code}"
            release_id = f"system-release-{code}-v1"
            driver = str(spec["connection_driver"])
            parser_plat = str(spec["parser_platform"])
            cmds = PLATFORM_ACTION_COMMANDS.get(code) or {}
            safety_json = '{"allowed_prefixes": ["show", "display"], "read_only": true}'
            rel_checksum = _checksum({"profile": code, "driver": driver, "parser": parser_plat, "commands": cmds})
            conn.execute(
                "INSERT INTO platform_profiles (id, tenant_id, platform_code, name_zh, name_en, vendor, connection_driver, parser_platform, source, status, description, current_release_id, created_by, created_at, updated_at, lock_version, adaptation_status, sample_status) "
                "VALUES (?, NULL, ?, ?, ?, ?, ?, ?, 'SYSTEM', 'ACTIVE', '', NULL, 'system', ?, ?, 1, 'BASELINE', 'MISSING') ON CONFLICT DO NOTHING",
                (profile_id, code, spec["name_zh"], spec["name_en"], spec["vendor"], driver, parser_plat, now, now),
            )
            conn.execute(
                "INSERT INTO platform_releases (id, profile_id, release_number, status, connection_driver, parser_platform, safety_policy_json, checksum, validation_status, validation_result_json, created_by, submitted_by, approved_by, published_by, created_at, updated_at, lock_version) "
                "VALUES (?, ?, 1, 'PUBLISHED', ?, ?, ?, ?, 'PASSED', '{\"seed\":true}', 'system', '', 'system', 'system', ?, ?, 1) ON CONFLICT DO NOTHING",
                (release_id, profile_id, driver, parser_plat, safety_json, rel_checksum, now, now),
            )
            for action_code, cmd in sorted(cmds.items()):
                act_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"nexora:system-action:{release_id}:{action_code}"))
                conn.execute(
                    "INSERT INTO platform_release_actions (id, release_id, action_code, command, field_contract_json, command_checksum, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, '{}', ?, ?, ?) ON CONFLICT DO NOTHING",
                    (act_id, release_id, action_code, cmd, _checksum(cmd), now, now),
                )
            conn.execute(
                "UPDATE platform_profiles SET current_release_id = ? WHERE id = ? AND current_release_id IS NULL",
                (release_id, profile_id),
            )
            inserted += 1
        conn.commit()
    except Exception as exc:
        logger.debug("ensure_missing_system_profiles skipped: %s", exc)
        try:
            conn.rollback()
        except Exception:
            pass
        return 0
    return inserted


def list_profiles(user: dict[str, Any]) -> list[dict[str, Any]]:
    with _db_conn() as conn:
        ensure_missing_system_profiles(conn)
        scope_sql, params = _profile_scope_clause(user)
        stats_sql, stats_params = _device_stats_join(conn, user)
        rows = conn.execute(
            f"{_PROFILE_SELECT_SQL} {stats_sql} WHERE p.status <> 'ARCHIVED' {scope_sql} ORDER BY p.source, p.platform_code",
            [*stats_params, *params],
        ).fetchall()
        visible = []
        for row in rows:
            profile = _row_dict(row) or {}
            try:
                _authorize_profile_action(user, profile, "view")
            except PlatformRegistryError:
                continue
            visible.append(_with_platform_catalog_metadata(profile))
        return visible

def get_profile(profile_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        scope_sql, params = _profile_scope_clause(user)
        stats_sql, stats_params = _device_stats_join(conn, user)
        row = conn.execute(f"{_PROFILE_SELECT_SQL} {stats_sql} WHERE p.id = ? {scope_sql}", [*stats_params, profile_id, *params]).fetchone()
        if not row:
            raise PlatformRegistryError("PLATFORM_NOT_FOUND", "Platform profile not found", status_code=404)
        result = _row_dict(row) or {}
        _assert_profile_access(conn, profile_id, user)
        result["releases"] = [_row_dict(i) for i in conn.execute("SELECT * FROM platform_releases WHERE profile_id = ? ORDER BY release_number DESC", (profile_id,)).fetchall()]
        result["identification_rules"] = [
            _row_dict(i) for i in conn.execute(
                "SELECT id, command, match_type, pattern, logic_group, rule_order, confidence, negate, enabled "
                "FROM platform_identification_rules WHERE platform_profile_id = ? ORDER BY rule_order, id",
                (profile_id,),
            ).fetchall()
        ]
        return result

def create_profile(payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    code = validate_platform_code(payload.get("platform_code"))
    driver = str(payload.get("connection_driver") or "").strip().lower()
    if driver not in ALLOWED_CONNECTION_DRIVERS:
        raise PlatformRegistryError("INVALID_CONNECTION_DRIVER", "connection_driver is not in the system allowlist")
    tenant_id = tenant_id_for_write(user=user)
    from core.rbac import authorize_resource
    if not authorize_resource(user, "platform", "create", tenant_id=tenant_id):
        raise PlatformRegistryError("PLATFORM_SCOPE_DENIED", "Platform create permission is required", status_code=403)
    profile_id, now = str(uuid.uuid4()), _now()
    with _db_conn() as conn:
        try:
            conn.execute(
                "INSERT INTO platform_profiles (id, tenant_id, platform_code, name_zh, name_en, vendor, connection_driver, parser_platform, source, status, description, created_by, created_at, updated_at, lock_version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CUSTOM', 'ACTIVE', ?, ?, ?, ?, 1)",
                (profile_id, tenant_id, code, payload.get("name_zh") or code, payload.get("name_en") or code, payload.get("vendor") or "", driver, payload.get("parser_platform") or code, payload.get("description") or "", user.get("id") or user.get("username") or "", now, now),
            )
            conn.commit()
            return get_profile(profile_id, user)
        except Exception:
            conn.rollback()
            raise

def update_profile(profile_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        try:
            _lock_profile_for_write(conn, profile_id)
            profile = _assert_profile_access(conn, profile_id, user)
            _assert_profile_writable(profile)
            updates = {k: payload[k] for k in ("platform_code", "name_zh", "name_en", "vendor", "connection_driver", "parser_platform", "description") if k in payload}
            if not updates:
                return profile
            if "platform_code" in updates:
                updates["platform_code"] = validate_platform_code(updates["platform_code"])
            if "connection_driver" in updates:
                driver = str(updates["connection_driver"] or "").strip().lower()
                if driver not in ALLOWED_CONNECTION_DRIVERS:
                    raise PlatformRegistryError("INVALID_CONNECTION_DRIVER", "connection_driver is not in the system allowlist")
                updates["connection_driver"] = driver
            if "parser_platform" in updates:
                pp = str(updates["parser_platform"] or "").strip().lower()
                if not pp:
                    raise PlatformRegistryError("INVALID_PARSER_PLATFORM", "parser_platform is required")
                updates["parser_platform"] = pp
            for k in ("name_zh", "name_en", "vendor", "description"):
                if k in updates:
                    updates[k] = str(updates[k] or "").strip()
            bound_count = _profile_bound_device_count(conn, profile_id)
            if bound_count and any(k in updates and str(updates[k]) != str(profile.get(k) or "") for k in ("platform_code", "connection_driver", "parser_platform")):
                raise PlatformRegistryError("PLATFORM_IDENTITY_LOCKED", f"Platform identity cannot change while {bound_count} device(s) are bound", status_code=409)
            if "platform_code" in updates and updates["platform_code"] != profile.get("platform_code"):
                tid = profile.get("tenant_id")
                if conn.execute(
                    "SELECT id FROM platform_profiles WHERE id <> ? AND platform_code = ? AND ((tenant_id = ?) OR (tenant_id IS NULL AND ? IS NULL)) LIMIT 1",
                    (profile_id, updates["platform_code"], tid, tid),
                ).fetchone():
                    raise PlatformRegistryError("PLATFORM_CODE_CONFLICT", "A platform with this code already exists in the same scope", status_code=409)
            conn.execute(
                f"UPDATE platform_profiles SET {', '.join(f'{k} = ?' for k in updates)}, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?",
                (*updates.values(), _now(), profile_id),
            )
            conn.commit()
            invalidate_platform_registry_cache()
            return get_profile(profile_id, user)
        except Exception:
            conn.rollback()
            raise

def delete_profile(profile_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        try:
            _lock_profile_for_write(conn, profile_id)
            profile = _assert_profile_access(conn, profile_id, user)
            _assert_profile_writable(profile)
            bound_count = _profile_bound_device_count(conn, profile_id)
            if bound_count:
                raise PlatformRegistryError("PLATFORM_BOUND_DEVICES", f"Platform has {bound_count} bound device(s) and cannot be deleted", status_code=409)
            conn.execute("UPDATE platform_profiles SET status = 'ARCHIVED', updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (_now(), profile_id))
            conn.commit()
            invalidate_platform_registry_cache()
            return {"id": profile_id, "status": "ARCHIVED", "deleted": True, "bound_device_count": 0}
        except Exception:
            conn.rollback()
            raise

def create_release(profile_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    profile = get_profile(profile_id, user)
    _assert_profile_writable(profile)
    now = _now()
    with _db_conn() as conn:
        try:
            _lock_profile_for_write(conn, profile_id)
            existing = conn.execute("SELECT * FROM platform_releases WHERE profile_id = ? AND status = 'DRAFT' ORDER BY release_number DESC LIMIT 1", (profile_id,)).fetchone()
            if existing:
                eid = existing["id"]
                if not conn.execute("SELECT COUNT(*) AS count FROM platform_release_actions WHERE release_id = ?", (eid,)).fetchone()["count"]:
                    published = _find_published_release(conn, profile_id, profile.get("current_release_id") or "")
                    if published:
                        src = conn.execute("SELECT action_code, command, field_contract_json, command_checksum FROM platform_release_actions WHERE release_id = ? ORDER BY action_code", (published["id"],)).fetchall()
                        _copy_release_actions(conn, src, eid, now)
                        copied = [dict(r) for r in conn.execute("SELECT action_code, command, field_contract_json FROM platform_release_actions WHERE release_id = ? ORDER BY action_code", (eid,)).fetchall()]
                        conn.execute("UPDATE platform_releases SET checksum = ?, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (_checksum(copied), now, eid))
                conn.commit()
                return _row_dict(conn.execute("SELECT * FROM platform_releases WHERE id = ?", (eid,)).fetchone()) or {}
            release_id = str(uuid.uuid4())
            next_num = conn.execute("SELECT COALESCE(MAX(release_number), 0) + 1 AS next_number FROM platform_releases WHERE profile_id = ?", (profile_id,)).fetchone()["next_number"]
            published = _find_published_release(conn, profile_id, profile.get("current_release_id") or "", cols="id, safety_policy_json")
            src = conn.execute("SELECT action_code, command, field_contract_json, command_checksum FROM platform_release_actions WHERE release_id = ? ORDER BY action_code", (published["id"],)).fetchall() if published else []
            safety_policy = payload.get("safety_policy") or (published["safety_policy_json"] if published else None)
            if isinstance(safety_policy, str):
                try:
                    safety_policy = json.loads(safety_policy)
                except (TypeError, ValueError):
                    safety_policy = {"read_only": True}
            conn.execute(
                "INSERT INTO platform_releases (id, profile_id, release_number, status, connection_driver, parser_platform, safety_policy_json, checksum, created_by, created_at, updated_at, lock_version) "
                "VALUES (?, ?, ?, 'DRAFT', ?, ?, ?, ?, ?, ?, ?, 1)",
                (release_id, profile_id, next_num, profile["connection_driver"], profile["parser_platform"], _json(safety_policy or {"read_only": True}), _checksum([dict(r) for r in src]), user.get("id") or user.get("username") or "", now, now),
            )
            _copy_release_actions(conn, src, release_id, now)
            conn.commit()
            return _row_dict(conn.execute("SELECT * FROM platform_releases WHERE id = ?", (release_id,)).fetchone()) or {}
        except Exception:
            conn.rollback()
            raise

def list_release_actions(profile_id: str, user: dict[str, Any], release_id: str | None = None) -> list[dict[str, Any]]:
    profile = get_profile(profile_id, user)
    target_release_id = str(release_id or profile.get("current_release_id") or "").strip()
    with _db_conn() as conn:
        if target_release_id:
            rel = conn.execute("SELECT id, profile_id FROM platform_releases WHERE id = ?", (target_release_id,)).fetchone()
            if not rel or str(rel["profile_id"]) != str(profile_id):
                raise PlatformRegistryError("RELEASE_NOT_FOUND", "Platform release not found", status_code=404)
        rows = conn.execute(
            "SELECT d.*, a.command, a.field_contract_json, a.command_checksum "
            "FROM action_definitions d LEFT JOIN platform_release_actions a ON a.action_code = d.action_code AND a.release_id = ? ORDER BY d.action_code",
            (target_release_id or None,),
        ).fetchall()
        return [_row_dict(r) for r in rows]

@lru_cache(maxsize=1024)
def _resolve_action_mapping_cached(canonical: str, action_code: str) -> dict[str, Any]:
    with _db_conn() as conn:
        row = conn.execute(
            """SELECT p.platform_code, p.connection_driver, p.parser_platform, r.id AS platform_release_id,
                      r.release_number, r.checksum AS release_checksum, a.command, a.field_contract_json, a.command_checksum
               FROM platform_profiles p JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
               JOIN platform_release_actions a ON a.release_id = r.id
               WHERE p.platform_code = ? AND a.action_code = ? AND p.source = 'SYSTEM'""",
            (canonical, action_code),
        ).fetchone()
        if not row:
            raise PlatformRegistryError("UNSUPPORTED_ACTION", f"No published mapping for {canonical}/{action_code}")
        return _row_dict(row) or {}

def preview_platform_migration(user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        from core.rbac import authorize_resource
        if not authorize_resource(user, "platform", "view", tenant_id=tenant_scope_for_user(user)):
            raise PlatformRegistryError("PLATFORM_SCOPE_DENIED", "Platform view permission is required", status_code=403)
        scope_sql, scope_params = _device_scope_filter(conn, user, action="view")
        device_rows = conn.execute(
            f"""SELECT d.id, d.hostname, d.platform, d.platform_profile_id, d.platform_source, d.platform_locked, d.tenant_id,
                       p.platform_code AS bound_platform_code, p.source AS bound_profile_source
                FROM devices d LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id
                {f'WHERE {scope_sql}' if scope_sql else ''} ORDER BY d.hostname, d.id""",
            scope_params,
        ).fetchall()
        known_aliases = set(PLATFORM_ALIASES) | set(PLATFORM_ALIASES.values())
        device_conflicts: list[dict[str, Any]] = []
        counts = {"total": len(device_rows), "bound": 0, "unbound": 0, "legacy_platform_values": 0, "unknown_platform_values": 0, "locked": 0}
        for row in device_rows:
            item = _row_dict(row) or {}
            platform = str(item.get("platform") or "").strip().lower()
            bound = str(item.get("platform_profile_id") or "").strip()
            counts["bound" if bound else "unbound"] += 1
            if bool(item.get("platform_locked")):
                counts["locked"] += 1
            if platform:
                counts["legacy_platform_values"] += 1
                if platform not in known_aliases:
                    counts["unknown_platform_values"] += 1
                    device_conflicts.append({"kind": "UNKNOWN_PLATFORM", "device_id": item.get("id"), "hostname": item.get("hostname") or "", "platform": item.get("platform") or ""})
            if bound and not item.get("bound_platform_code"):
                device_conflicts.append({"kind": "MISSING_PROFILE", "device_id": item.get("id"), "hostname": item.get("hostname") or "", "platform_profile_id": bound})
        template_root = Path(__file__).resolve().parents[2] / "data" / "textfsm_templates"
        template_files = sorted(template_root.glob("*.textfsm")) if template_root.exists() else []
        known_parsers = {str(i.get("parser_platform") or "").lower() for i in SYSTEM_PROFILES}
        template_conflicts = [
            {"kind": "UNKNOWN_TEMPLATE_PLATFORM", "filename": p.name}
            for p in template_files if not any(p.stem.lower().startswith(f"{pl}_") for pl in known_parsers)
        ]
        return {
            "read_only": True, "legacy_compatibility_unchanged": True, "canonical_platform": "h3c_comware",
            "devices": counts, "device_conflicts": device_conflicts,
            "file_templates": {"count": len(template_files), "conflicts": template_conflicts},
            "summary": {"conflict_count": len(device_conflicts) + len(template_conflicts), "safe_to_review": True},
        }

def invalidate_platform_registry_cache() -> None:
    _resolve_action_mapping_cached.cache_clear()

def resolve_action_mapping(platform_code: str, action_code: str) -> dict[str, Any]:
    return dict(_resolve_action_mapping_cached(normalize_platform_code(platform_code), action_code))

def resolve_device_action_code(device_id: str, command: str) -> str | None:
    with _db_conn() as conn:
        row = conn.execute(
            """SELECT a.action_code FROM devices d
               JOIN platform_profiles p ON p.id = d.platform_profile_id
               JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
               JOIN platform_release_actions a ON a.release_id = r.id
               WHERE d.id = ? AND LOWER(TRIM(a.command)) = LOWER(TRIM(?))""",
            (device_id, command),
        ).fetchone()
        return str(row["action_code"]) if row else None

def _validate_bound_device_command(device: dict[str, Any], action_code: str, parameters: dict[str, Any] | None) -> str:
    if not platform_vendors_match(device.get("vendor"), device.get("profile_vendor")):
        raise PlatformRegistryError("PLATFORM_VENDOR_MISMATCH", "Device vendor does not match its bound platform Profile", status_code=409)
    if not platform_codes_match(device.get("platform"), device.get("platform_code"), device.get("parser_platform")):
        raise PlatformRegistryError("PLATFORM_PROFILE_MISMATCH", "Device platform does not match its bound platform Profile", status_code=409)
    if not device.get("current_release_id") or not device.get("release_number"):
        raise PlatformRegistryError("NO_PUBLISHED_RELEASE", "Device has no published platform release")
    if not device.get("command"):
        raise PlatformRegistryError("UNSUPPORTED_ACTION", "The current platform release does not map this action")
    _validate_action_parameter_contract(action_code, device["command"])
    resolved_command = _render_action_command(device["command"], parameters)
    if not is_safe_read_command(resolved_command, device.get("connection_driver") or ""):
        raise PlatformRegistryError("UNSAFE_COMMAND", "Release contains an unsafe command")
    return resolved_command

def preview_platform_action(device_id: str, action_code: str, *, user: dict[str, Any], parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    if not action_code or not _ACTION_CODE_RE.fullmatch(action_code):
        raise PlatformRegistryError("INVALID_ACTION_CODE", "Invalid action_code")
    with _db_conn() as conn:
        row = conn.execute(
            """SELECT d.*, p.id AS profile_id, p.vendor AS profile_vendor, p.platform_code, p.connection_driver,
                      p.parser_platform, p.current_release_id, r.release_number, r.checksum AS release_checksum,
                      a.command, a.command_checksum, def.sensitive_level
               FROM devices d LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id
               LEFT JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
               LEFT JOIN platform_release_actions a ON a.release_id = r.id AND a.action_code = ?
               LEFT JOIN action_definitions def ON def.action_code = ? WHERE d.id = ?""",
            (action_code, action_code, device_id),
        ).fetchone()
        if not row:
            raise PlatformRegistryError("DEVICE_NOT_FOUND", "Device not found", status_code=404)
        device = _row_dict(row) or {}
        _authorize_action_device(user, device)
        if action_code == "get_transceivers":
            return {"success": True, "action_code": action_code, "command": None, "execution_mode": "snmp", "message": "Optical module data is collected through SNMP."}
        resolved_command = _validate_bound_device_command(device, action_code, parameters)
        if device.get("sensitive_level") == "sensitive" and user.get("role") != "Administrator":
            raise PlatformRegistryError("SENSITIVE_ACTION_FORBIDDEN", "Sensitive action requires Administrator permission", status_code=403)
        return {
            "success": True, "action_code": action_code, "platform_release_id": device["current_release_id"],
            "release_number": device["release_number"], "release_checksum": device["release_checksum"],
            "command": resolved_command, "command_checksum": device.get("command_checksum"),
            "resolved_command_checksum": _checksum(resolved_command),
        }

def _record_platform_action_run(conn, device: dict[str, Any], metadata: dict[str, Any], raw_output: str = "") -> None:
    raw_ciphertext, raw_placeholder, raw_expiry, retention_days = None, "{}", None, 7
    try:
        policy = conn.execute("SELECT raw_output_retention_days, failure_output_retention_days FROM action_definitions WHERE action_code = ?", (metadata.get("action_code"),)).fetchone()
        if policy:
            retention_days = max(1, min(3650, int((policy[1] if not metadata.get("success") else policy[0]) or retention_days)))
    except Exception:
        retention_days = 7
    should_store_sample = bool(
        raw_output
        and (
            not metadata.get("success")
            or metadata.get("error_code") in {"TEMPLATE_NOT_MATCHED", "DEVICE_COMMAND_ERROR"}
        )
        and str(metadata.get("action_code") or "") not in RAW_OUTPUT_ACTION_CODES
    )
    if should_store_sample:
        raw_ciphertext, raw_placeholder, raw_expiry, _ = protect_output(redact_raw_output(raw_output), retention_days=retention_days)
    conn.execute(
        """INSERT INTO platform_action_runs
           (id, tenant_id, device_id, platform_profile_id, platform_release_id, action_code, status, failure_stage,
            error_code, record_count, duration_ms, output_bytes, raw_output, raw_output_encrypted, raw_output_expires_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()), device.get("tenant_id"), device.get("id"), device.get("profile_id"),
            metadata.get("platform_release_id"), metadata.get("action_code"),
            "SUCCESS" if metadata.get("success") else "FAILED", metadata.get("failure_stage"),
            metadata.get("error_code"), int(metadata.get("record_count") or 0),
            int(metadata.get("duration_ms") or 0), int(metadata.get("output_bytes") or 0),
            raw_placeholder, raw_ciphertext, raw_expiry, _now(),
        ),
    )

def _release_for_id(conn, release_id: str, *, lock: bool = False) -> dict[str, Any]:
    import database as _database
    suffix = " FOR UPDATE" if lock and _database._USE_PG else ""
    row = conn.execute(f"SELECT * FROM platform_releases WHERE id = ?{suffix}", (release_id,)).fetchone()
    if not row:
        raise PlatformRegistryError("RELEASE_NOT_FOUND", "Platform release not found", status_code=404)
    return _row_dict(row) or {}

def _validate_release_actions(actions, connection_driver: str, checksum: Any) -> dict[str, Any]:
    errors = [{"code": "UNSAFE_COMMAND", "action_code": a["action_code"]} for a in actions if not is_safe_read_command(a["command"], connection_driver)]
    if not actions:
        errors.append({"code": "NO_ACTIONS", "message": "Release must contain at least one action"})
    return {"valid": not errors, "errors": errors, "action_count": len(actions), "regression": [], "checksum": checksum}

def delete_release(release_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        try:
            import database as _database
            if not _database._USE_PG:
                conn.execute("BEGIN IMMEDIATE")
            release = _release_for_id(conn, release_id, lock=_database._USE_PG)
            profile = _assert_profile_access(conn, release["profile_id"], user)
            _assert_profile_writable(profile)
            if release["status"] != "DRAFT":
                raise PlatformRegistryError("RELEASE_IMMUTABLE", "Only draft releases can be deleted")
            if str(profile.get("current_release_id") or "") == str(release_id):
                raise PlatformRegistryError("RELEASE_DELETE_CURRENT", "The current published release cannot be deleted", status_code=409)
            conn.execute("DELETE FROM platform_releases WHERE id = ?", (release_id,))
            conn.commit()
            invalidate_platform_registry_cache()
            return {"id": release_id, "profile_id": release["profile_id"], "deleted": True}
        except PlatformRegistryError:
            raise
        except Exception:
            conn.rollback()
            raise

def update_release_action(release_id: str, action_code: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        try:
            import database as _database
            if not _database._USE_PG:
                conn.execute("BEGIN IMMEDIATE")
            release = _release_for_id(conn, release_id, lock=_database._USE_PG)
            profile = _assert_profile_access(conn, release["profile_id"], user)
            _assert_profile_writable(profile)
            if release["status"] != "DRAFT":
                raise PlatformRegistryError("RELEASE_IMMUTABLE", "Only draft releases can be edited")
            definition = conn.execute("SELECT * FROM action_definitions WHERE action_code = ?", (action_code,)).fetchone()
            if not definition:
                raise PlatformRegistryError("UNSUPPORTED_ACTION", "Unknown action_code")
            command = str(payload.get("command") or "").strip()
            if not is_safe_read_command(command, profile["connection_driver"]):
                raise PlatformRegistryError("UNSAFE_COMMAND", "Only one read-only show/display command is allowed")
            _validate_action_parameter_contract(action_code, command)
            contract = payload.get("field_contract") or {
                "required": json.loads(definition["required_fields_json"] or "[]"),
                "optional": json.loads(definition["optional_fields_json"] or "[]"),
            }
            now = _now()
            conn.execute(
                """INSERT INTO platform_release_actions (id, release_id, action_code, command, field_contract_json, command_checksum, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(release_id, action_code) DO UPDATE SET
                     command=excluded.command, field_contract_json=excluded.field_contract_json,
                     command_checksum=excluded.command_checksum, updated_at=excluded.updated_at""",
                (str(uuid.uuid4()), release_id, action_code, command, _json(contract), _checksum(command), now, now),
            )
            actions = [dict(r) for r in conn.execute("SELECT action_code, command, field_contract_json FROM platform_release_actions WHERE release_id = ? ORDER BY action_code", (release_id,)).fetchall()]
            conn.execute("UPDATE platform_releases SET checksum = ?, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (_checksum(actions), now, release_id))
            conn.commit()
            invalidate_platform_registry_cache()
            return _row_dict(conn.execute(
                "SELECT id, release_id, action_code, command, field_contract_json, command_checksum, created_at, updated_at "
                "FROM platform_release_actions WHERE release_id = ? AND action_code = ?",
                (release_id, action_code),
            ).fetchone()) or {}
        except PlatformRegistryError:
            raise
        except Exception:
            conn.rollback()
            raise

def validate_release(release_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        release = _release_for_id(conn, release_id)
        profile = _assert_profile_access(conn, release["profile_id"], user)
        _assert_profile_writable(profile)
        actions = conn.execute(
            "SELECT a.*, d.max_output_bytes, d.max_records FROM platform_release_actions a "
            "JOIN action_definitions d ON d.action_code = a.action_code WHERE a.release_id = ?",
            (release_id,),
        ).fetchall()
        result = _validate_release_actions(actions, profile.get("connection_driver", ""), release.get("checksum"))
        conn.execute(
            "UPDATE platform_releases SET validation_status = ?, validation_result_json = ?, updated_at = ? WHERE id = ?",
            ("PASSED" if result["valid"] else "FAILED", _json(result), _now(), release_id),
        )
        conn.commit()
        return result

def transition_release(release_id: str, event: str, user: dict[str, Any], *, reason: str = "") -> dict[str, Any]:
    target = {"submit": ("DRAFT", "IN_REVIEW"), "withdraw": ("IN_REVIEW", "DRAFT"), "approve": ("IN_REVIEW", "APPROVED"), "reject": ("IN_REVIEW", "DRAFT"), "publish": ("APPROVED", "PUBLISHED")}.get(event)
    if not target:
        raise PlatformRegistryError("INVALID_RELEASE_EVENT", "Unsupported release transition")
    with _db_conn() as conn:
        try:
            import database as _database
            from core.rbac import authorize_resource
            if not _database._USE_PG:
                conn.execute("BEGIN IMMEDIATE")
            release = _release_for_id(conn, release_id, lock=True)
            profile = _assert_profile_access(conn, release["profile_id"], user)
            _assert_profile_writable(profile)
            if event == "publish" and _database._USE_PG:
                conn.execute("SELECT id FROM platform_profiles WHERE id = ? FOR UPDATE", (release["profile_id"],)).fetchone()
            if release["status"] != target[0]:
                raise PlatformRegistryError("INVALID_RELEASE_STATE", f"Release must be {target[0]} before {event}")
            actor = str(user.get("id") or user.get("username") or "")
            if event == "withdraw":
                if actor not in ({str(release.get("submitted_by") or ""), str(release.get("created_by") or "")} - {""}):
                    raise PlatformRegistryError("RELEASE_WITHDRAW_FORBIDDEN", "Only the release submitter can withdraw an in-review release", status_code=403)
                if not authorize_resource(user, "platform", "submit", tenant_id=profile.get("tenant_id")):
                    raise PlatformRegistryError("RELEASE_ROLE_FORBIDDEN", "Platform submit permission is required to withdraw a release", status_code=403)
            if event in {"approve", "reject"} and release.get("created_by") == (user.get("id") or user.get("username")):
                code = "SELF_APPROVAL_FORBIDDEN" if event == "approve" else "SELF_REVIEW_FORBIDDEN"
                raise PlatformRegistryError(code, f"The creator cannot {event} their own release", status_code=403)
            if event in {"approve", "reject", "publish"}:
                perm = "approve" if event == "reject" else event
                if not authorize_resource(user, "platform", perm, tenant_id=profile.get("tenant_id")):
                    raise PlatformRegistryError("RELEASE_ROLE_FORBIDDEN", f"Platform permission is required to {perm} a release", status_code=403)
            now = _now()
            metadata: dict[str, Any] = {"from": target[0], "to": target[1]}
            if event != "withdraw" and str(reason or "").strip():
                metadata["reason"] = str(reason).strip()[:2000]
            if event in {"reject", "withdraw"}:
                conn.execute(
                    "UPDATE platform_releases SET status = 'DRAFT', validation_status = 'PENDING', validation_result_json = '{}', "
                    "approved_by = '', updated_at = ?, lock_version = lock_version + 1 WHERE id = ?",
                    (now, release_id),
                )
                _insert_release_audit(conn, release_id, event.upper(), user, metadata, now)
                conn.commit()
                invalidate_platform_registry_cache()
                return _release_for_id(conn, release_id)
            actions = conn.execute("SELECT a.command, a.action_code FROM platform_release_actions a WHERE a.release_id = ?", (release_id,)).fetchall()
            validation = _validate_release_actions(actions, profile.get("connection_driver", ""), release.get("checksum"))
            conn.execute(
                "UPDATE platform_releases SET validation_status = ?, validation_result_json = ?, updated_at = ? WHERE id = ?",
                ("PASSED" if validation["valid"] else "FAILED", _json(validation), now, release_id),
            )
            if not validation["valid"]:
                conn.commit()
                raise PlatformRegistryError("RELEASE_VALIDATION_FAILED", "Release validation failed")
            actor_col = {"submit": "submitted_by", "approve": "approved_by", "publish": "published_by"}[event]
            conn.execute(f"UPDATE platform_releases SET status = ?, {actor_col} = ?, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (target[1], actor, now, release_id))
            _insert_release_audit(conn, release_id, event.upper(), user, metadata, now)
            if event == "publish":
                conn.execute("UPDATE platform_releases SET status = 'DEPRECATED', updated_at = ? WHERE profile_id = ? AND status = 'PUBLISHED' AND id <> ?", (now, release["profile_id"], release_id))
                conn.execute("UPDATE platform_profiles SET current_release_id = ?, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (release_id, now, release["profile_id"]))
            conn.commit()
            invalidate_platform_registry_cache()
            return _release_for_id(conn, release_id)
        except PlatformRegistryError:
            raise
        except Exception:
            conn.rollback()
            raise

def rollback_profile(profile_id: str, release_id: str | None, user: dict[str, Any]) -> dict[str, Any]:
    with _db_conn() as conn:
        _lock_profile_for_write(conn, profile_id)
        profile = _assert_profile_access(conn, profile_id, user)
        _assert_profile_writable(profile)
        from core.rbac import authorize_resource
        if not authorize_resource(user, "platform", "rollback", tenant_id=profile.get("tenant_id")):
            raise PlatformRegistryError("RELEASE_ROLE_FORBIDDEN", "Platform rollback permission is required", status_code=403)
        target = release_id or conn.execute("SELECT id FROM platform_releases WHERE profile_id = ? AND status = 'DEPRECATED' ORDER BY release_number DESC LIMIT 1", (profile_id,)).fetchone()
        target_id = release_id or (target["id"] if target else None)
        if not target_id:
            raise PlatformRegistryError("NO_ROLLBACK_TARGET", "No previously published release is available")
        if not conn.execute("SELECT id FROM platform_releases WHERE id = ? AND profile_id = ? AND status IN ('PUBLISHED', 'DEPRECATED')", (target_id, profile_id)).fetchone():
            raise PlatformRegistryError("INVALID_ROLLBACK_TARGET", "Rollback target must be a release from this profile")
        now = _now()
        conn.execute("UPDATE platform_releases SET status = 'DEPRECATED', updated_at = ? WHERE profile_id = ? AND status = 'PUBLISHED'", (now, profile_id))
        conn.execute("UPDATE platform_releases SET status = 'PUBLISHED', updated_at = ? WHERE id = ?", (now, target_id))
        conn.execute("UPDATE platform_profiles SET current_release_id = ?, updated_at = ?, lock_version = lock_version + 1 WHERE id = ?", (target_id, now, profile_id))
        _insert_release_audit(conn, target_id, "ROLLBACK", user, {"profile_id": profile_id}, now)
        conn.commit()
        invalidate_platform_registry_cache()
        return _row_dict(conn.execute("SELECT * FROM platform_releases WHERE id = ?", (target_id,)).fetchone()) or {}

def _canonical_field_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")

def _normalize_records(records: list[dict[str, Any]], max_records: int, *, expected_fields: set[str] | None = None) -> list[dict[str, Any]]:
    result = []
    expected = {_canonical_field_name(i) for i in (expected_fields or set())}
    for record in records[:max_records]:
        normalized = {_canonical_field_name(k): (v.strip() if isinstance(v, str) else v) for k, v in (record or {}).items()}
        for target in expected:
            if target in normalized:
                continue
            for alias in _FIELD_ALIASES.get(target, (target,)):
                ak = _canonical_field_name(alias)
                if ak in normalized and normalized[ak] not in (None, ""):
                    normalized[target] = normalized[ak]
                    break
        if {"system_id", "level"} <= expected and not normalized.get("level") and normalized.get("type") in ("L1", "L2", "L1L2"):
            normalized["level"] = normalized["type"]
        if "usage" in expected and normalized.get("usage") in (None, ""):
            fr = str(normalized.get("free_ratio") or "").strip()
            if fr.endswith("%"):
                try:
                    normalized["usage"] = f"{100 - float(fr[:-1]):g}%"
                except ValueError:
                    pass
        if "metric" in expected or "as_path" in expected:
            tokens = str(normalized.get("attributes") or "").strip().split()
            if tokens:
                if "metric" in expected and normalized.get("metric") in (None, ""):
                    normalized["metric"] = tokens[0]
                if "as_path" in expected and normalized.get("as_path") in (None, ""):
                    if len(tokens) >= 4:
                        normalized["as_path"] = " ".join(tokens[3:])
                    elif len(tokens) >= 2:
                        normalized["as_path"] = tokens[-1]
        result.append(normalized)
    return result

def _field_contract(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    try:
        contract = json.loads(value) if isinstance(value, str) else value
    except (TypeError, json.JSONDecodeError):
        raise PlatformRegistryError("INVALID_FIELD_CONTRACT", "Field contract must be valid JSON")
    if not isinstance(contract, dict):
        raise PlatformRegistryError("INVALID_FIELD_CONTRACT", "Field contract must be an object")
    req = contract.get("required") or contract.get("required_fields") or []
    opt = contract.get("optional") or contract.get("optional_fields") or []
    types = contract.get("types") or contract.get("field_types") or {}
    if not isinstance(req, list) or not isinstance(opt, list) or not isinstance(types, dict):
        raise PlatformRegistryError("INVALID_FIELD_CONTRACT", "Field contract has an invalid shape")
    return {
        "required": [_canonical_field_name(i) for i in req if str(i).strip()],
        "optional": [_canonical_field_name(i) for i in opt if str(i).strip()],
        "types": {_canonical_field_name(k): str(v).lower() for k, v in types.items()},
    }

def _coerce_field_types(records: list[dict[str, Any]], contract: dict[str, Any]) -> None:
    for record in records:
        for field, kind in (contract.get("types") or {}).items():
            val = record.get(field)
            if val in (None, "") or not isinstance(val, str):
                continue
            s = val.strip()
            try:
                if kind == "integer" and re.fullmatch(r"[-+]?\d+", s):
                    record[field] = int(s)
                elif kind == "number" and re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", s):
                    record[field] = float(s) if "." in s else int(s)
                elif kind == "boolean" and s.lower() in {"true", "yes", "up", "on", "1"}:
                    record[field] = True
                elif kind == "boolean" and s.lower() in {"false", "no", "down", "off", "0"}:
                    record[field] = False
            except (TypeError, ValueError):
                continue

def _validate_field_contract(records: list[dict[str, Any]], contract: dict[str, Any]) -> None:
    if not contract:
        return
    required, types = set(contract.get("required") or []), contract.get("types") or {}
    for idx, rec in enumerate(records):
        missing = sorted(f for f in required if rec.get(f) in (None, ""))
        if missing:
            raise PlatformRegistryError("FIELD_CONTRACT_VIOLATION", f"Record {idx} is missing required fields: {', '.join(missing)}")
        for field, kind in types.items():
            if field not in rec or rec[field] in (None, ""):
                continue
            val = rec[field]
            valid = {"string": isinstance(val, str), "integer": isinstance(val, int) and not isinstance(val, bool), "number": isinstance(val, (int, float)) and not isinstance(val, bool), "boolean": isinstance(val, bool)}.get(kind)
            if valid is False:
                raise PlatformRegistryError("FIELD_CONTRACT_VIOLATION", f"Record {idx} field {field} has invalid type")

def _parser_label(template: Any) -> str:
    return "platform-parser"

def _collect_librenms_optical_action(device: dict[str, Any], *, max_records: int = 2000) -> dict[str, Any]:
    from services.snmp_librenms_optical_service import collect_librenms_optical
    collected = collect_librenms_optical(device)
    records = (collected.get("records") or [])[:max(1, min(2000, int(max_records or 2000)))]
    error_code, success = str(collected.get("error_code") or ""), bool(collected.get("success"))
    resp = {
        "success": success, "action_code": "get_transceivers", "command": None, "source": "snmp",
        "adapter": collected.get("adapter") or {}, "parser": "snmp-optical",
        "parse_status": "matched" if success and records else "no_data" if success else "unsupported_by_platform" if error_code == "UNSUPPORTED_VENDOR" else "failed",
        "records": records, "count": len(records), "raw_output": None,
    }
    if error_code:
        resp["error_code"] = error_code
    if collected.get("error"):
        resp["error"] = collected["error"]
    return resp

def execute_platform_action(
    device_id: str, action_code: str, *, user: dict[str, Any], parameters: dict[str, Any] | None = None,
    connection_options: dict[str, Any] | None = None, driver_factory=None, include_raw_output: bool = False,
    _session: PlatformActionSession | None = None, allow_auto_table: bool = False,
) -> dict[str, Any]:
    if not action_code or not _ACTION_CODE_RE.fullmatch(action_code):
        raise PlatformRegistryError("INVALID_ACTION_CODE", "Invalid action_code")
    started_at = time.perf_counter()
    with _db_conn() as conn:
        def _audit(event_type: str, metadata: dict[str, Any], raw_output: str = "") -> None:
            meta = {**metadata, "duration_ms": max(0, int((time.perf_counter() - started_at) * 1000)), "output_bytes": len(raw_output.encode("utf-8", errors="ignore")) if raw_output else 0}
            try:
                _record_platform_action_run(conn, device, meta, raw_output)
            except Exception:
                conn.rollback()
                logger.warning("Failed to persist platform action telemetry", exc_info=True)
            try:
                if meta.get("platform_release_id"):
                    _insert_release_audit(conn, meta["platform_release_id"], event_type, user, meta, _now())
                conn.commit()
            except Exception:
                conn.rollback()
                logger.warning("Failed to write platform action audit", exc_info=True)
        row = conn.execute(
            """SELECT d.*, p.id AS profile_id, p.vendor AS profile_vendor, p.platform_code, p.connection_driver,
                      p.parser_platform, p.current_release_id, r.checksum AS release_checksum, r.release_number,
                      a.command, a.field_contract_json, a.command_checksum, a.parser_template_version_id,
                      def.required_fields_json, def.optional_fields_json, def.field_types_json,
                      def.max_output_bytes, def.max_records, def.timeout_seconds, def.sensitive_level
               FROM devices d LEFT JOIN platform_profiles p ON p.id = d.platform_profile_id
               LEFT JOIN platform_releases r ON r.id = p.current_release_id AND r.status = 'PUBLISHED'
               LEFT JOIN platform_release_actions a ON a.release_id = r.id AND a.action_code = ?
               LEFT JOIN action_definitions def ON def.action_code = ? WHERE d.id = ?""",
            (action_code, action_code, device_id),
        ).fetchone()
        if not row:
            raise PlatformRegistryError("DEVICE_NOT_FOUND", "Device not found", status_code=404)
        device = _row_dict(row) or {}
        _authorize_action_device(user, device)
        if device.get("sensitive_level") == "sensitive" and user.get("role") != "Administrator":
            raise PlatformRegistryError("SENSITIVE_ACTION_FORBIDDEN", f"{action_code} requires Administrator permission", status_code=403)
        if action_code == "get_transceivers":
            resp = _collect_librenms_optical_action(device, max_records=device.get("max_records") or 2000)
            resp.update({"platform_release_id": device.get("current_release_id"), "release_number": device.get("release_number"), "release_checksum": device.get("release_checksum")})
            _audit("ACTION_EXECUTED", {
                "platform_release_id": device.get("current_release_id"), "device_id": device_id, "action_code": action_code,
                "success": resp["success"], "record_count": resp["count"], "parse_status": resp["parse_status"],
                "parser": resp["parser"], "source": "snmp", "error_code": resp.get("error_code"), "command": None,
            })
            return resp
        resolved_command = _validate_bound_device_command(device, action_code, parameters)
        cmd_csum = _checksum(resolved_command)
        logger.info("[netops-cli] event=platform_action_start device_id=%s action_code=%s public_platform=%s profile_platform=%s connection_driver=%s parser_platform=%s release_id=%s release_number=%s parser_template_version_id=%s command=%r",
                    device_id, action_code, device.get("platform"), device.get("platform_code"), device.get("connection_driver"),
                    device.get("parser_platform"), device.get("current_release_id"), device.get("release_number"), device.get("parser_template_version_id"), resolved_command)
        if _session is not None:
            if not _session.matches(device):
                raise PlatformRegistryError("ACTION_SESSION_STALE", "Platform action session no longer matches the current release")
            result = _session.send_command(resolved_command)
        else:
            if driver_factory is None:
                from drivers.factory import DriverFactory
                driver_factory = DriverFactory
            driver_type = _prepare_driver_device(device, user, connection_options)
            driver = driver_factory.get_driver(driver_type, device)
            logger.info("[netops-cli] event=platform_action_dispatch device_id=%s action_code=%s driver_type=%s connection_driver=%s command=%r",
                        device_id, action_code, driver_type, device.get("connection_driver"), resolved_command)
            with driver:
                result = driver.send_command(resolved_command)
        output = str(getattr(result, "output", "") or "")
        base_audit = {"platform_release_id": device["current_release_id"], "device_id": device_id, "action_code": action_code, "command": resolved_command, "command_checksum": device.get("command_checksum"), "resolved_command_checksum": cmd_csum}
        if not getattr(result, "success", False):
            logger.warning("[netops-cli] event=platform_action_failed device_id=%s action_code=%s release_id=%s command=%r result_command=%r result_type=%s error=%s",
                           device_id, action_code, device.get("current_release_id"), resolved_command, getattr(result, "command", ""), type(result).__name__, getattr(result, "error", "Command execution failed"))
            resp = {"success": False, "error_code": "CONNECTION_OR_COMMAND_FAILED", "error": getattr(result, "error", "Command execution failed"), "action_code": action_code, "platform_release_id": device["current_release_id"], "release_number": device["release_number"], "command": resolved_command, "resolved_command_checksum": cmd_csum, "parser": _parser_label(None)}
            _audit("ACTION_EXECUTED", {**base_audit, "success": False, "failure_stage": "connection", "error_code": resp["error_code"]})
            return resp
        out_bytes = len(output.encode("utf-8", errors="ignore"))
        logger.info("[netops-cli] event=platform_action_command_success device_id=%s action_code=%s command=%r output_bytes=%s output_lines=%s",
                    device_id, action_code, resolved_command, out_bytes, len(output.splitlines()))
        if out_bytes > int(device.get("max_output_bytes") or 2_000_000):
            resp = {"success": False, "error_code": "OUTPUT_LIMIT_EXCEEDED", "error": "Command output exceeds the action limit", "action_code": action_code, "platform_release_id": device["current_release_id"], "parser": _parser_label(None)}
            _audit("ACTION_EXECUTED", {**base_audit, "success": False, "failure_stage": "output_limit", "error_code": resp["error_code"]}, output)
            return resp
        try:
            from services.operational_data_service import parse_device_cli_output
            max_records = int(device.get("max_records") or 1000)
            auto_parse = parse_device_cli_output(
                device, resolved_command, output, max_records=max_records,
                allow_auto_table=(allow_auto_table and action_code not in RAW_OUTPUT_ACTION_CODES),
            )
            records = auto_parse.get("records") or []
            parser_label = auto_parse.get("parser") or _parser_label(None)
            try:
                contract = _field_contract(device.get("field_contract_json"))
                if not contract and device.get("required_fields_json"):
                    contract = _field_contract({
                        "required": json.loads(device["required_fields_json"] or "[]"),
                        "optional": json.loads(device.get("optional_fields_json") or "[]"),
                        "types": json.loads(device.get("field_types_json") or "{}"),
                    })
            except Exception:
                logger.info("Ignoring invalid action field contract action=%s", action_code, exc_info=True)
                contract = {}
            expected_fields = set(contract.get("required") or []) | set(contract.get("optional") or []) | set((contract.get("types") or {}).keys())
            normalized_records = _normalize_records(records, max_records, expected_fields=expected_fields)
            _coerce_field_types(normalized_records, contract)
            logger.info("[netops-cli] event=platform_action_parse_result device_id=%s action_code=%s parser=%s parser_platform=%s template=%s template_source=%s parse_status=%s record_count=%s",
                        device_id, action_code, parser_label, auto_parse.get("parser_platform"), auto_parse.get("template"), auto_parse.get("template_source"), auto_parse.get("parse_status"), len(normalized_records))
        except Exception as parse_exc:
            logger.warning("[netops-cli] event=platform_action_parse_failed action=%s device=%s parser_platform=%s parser_template_version_id=%s error_type=%s error=%s",
                           action_code, device_id, device.get("parser_platform"), device.get("parser_template_version_id"), type(parse_exc).__name__, parse_exc)
            auto_parse = {"records": [], "parse_status": "failed", "parser": "platform-parser", "parser_platform": device.get("parser_platform") or device.get("platform"), "template": None, "template_source": None, "message": str(parse_exc)}
            normalized_records, parser_label = [], "platform-parser"
        parse_status = auto_parse.get("parse_status") or ("matched" if normalized_records else "unmatched")
        # Runtime capability learning (non-blocking)
        try:
            from services.quick_ops_capability_service import classify_device_error, record_device_action_capability
            if parse_status == "device_error":
                cap_st, cap_reason = classify_device_error(str(auto_parse.get("message") or output))
                record_device_action_capability(
                    conn,
                    device_id=device_id,
                    action_code=action_code,
                    tenant_id=str(device.get("tenant_id") or ""),
                    status=cap_st,
                    reason=cap_reason,
                    command=resolved_command,
                    error_snippet=str(auto_parse.get("message") or output)[:200],
                )
            elif out_bytes > 0:
                record_device_action_capability(
                    conn,
                    device_id=device_id,
                    action_code=action_code,
                    tenant_id=str(device.get("tenant_id") or ""),
                    status="supported",
                    reason="",
                    command=resolved_command,
                )
        except Exception:
            logger.debug("Runtime capability recording skipped for %s/%s", device_id, action_code, exc_info=True)
        audit_failure_stage = None
        audit_error_code = None
        if action_code not in RAW_OUTPUT_ACTION_CODES and out_bytes > 0:
            if parse_status == "device_error":
                audit_failure_stage = "device_error"
                audit_error_code = "DEVICE_COMMAND_ERROR"
            elif parse_status in {"unmatched", "failed"} or parser_label == "auto-table":
                audit_failure_stage = "parse"
                audit_error_code = "TEMPLATE_NOT_MATCHED"
        resp = {
            "success": True, "error_code": None, "action_code": action_code,
            "platform_release_id": device["current_release_id"], "release_number": device["release_number"],
            "release_checksum": device["release_checksum"], "command": resolved_command,
            "command_checksum": device.get("command_checksum"), "resolved_command_checksum": cmd_csum,
            "parser": parser_label, "parser_selection": "automatic",
            "parser_platform": auto_parse.get("parser_platform"), "template": auto_parse.get("template"),
            "template_source": auto_parse.get("template_source"), "template_action_code": auto_parse.get("template_action_code"),
            "template_action_match": not auto_parse.get("template_action_code") or auto_parse.get("template_action_code") == action_code,
            "parse_status": parse_status, "parser_message": auto_parse.get("message") or None,
            "records": normalized_records, "raw_output": redact_raw_output(output) if include_raw_output else None,
        }
        _audit(
            "ACTION_EXECUTED",
            {
                **base_audit,
                "success": True,
                "record_count": len(normalized_records),
                "parse_status": parse_status,
                "parser": parser_label,
                "failure_stage": audit_failure_stage,
                "error_code": audit_error_code,
            },
            output,
        )
        return resp
