# -*- coding: utf-8 -*-
"""Builtin playbook scenarios and platform command-family templates."""
_SAME = object()
_PLATFORM_SPECS = [
    ('cisco_ios', 'Cisco', 'IOS / IOS-XE', 'Catalyst 3750/3850/9200/9300/9500, ISR 1000/4000, ASR 1000', '🔵'),
    ('cisco_nxos', 'Cisco', 'NX-OS', 'Nexus 3000/5000/7000/9000', '🟢'),
    ('cisco_iosxr', 'Cisco', 'IOS-XR', 'ASR 9000, NCS 5500/5000, 8000 Series', '🟣'),
    ('huawei_vrp', 'Huawei', 'VRP', 'CE12800/CE6800/CE5800, S5700/S6700/S7700, AR6000, NE Series', '🔴'),
    ('h3c_comware', 'H3C', 'Comware V7', 'S5500/S6800/S12500, MSR, SR8800', '🟠'),
    ('arista_eos', 'Arista', 'EOS', '7050X/7060X/7280R/7500R/7800R, 720XP', '⚪'),
    ('juniper_junos', 'Juniper', 'Junos', 'EX Series, QFX Series, MX Series, SRX Series', '🟤'),
    ('ruijie_rgos', 'Ruijie', 'RGOS', 'RG-S/CS/NBS 交换机、RG-R/RSR 路由器、RG-EG 网关', '🟦'),
    ('zte_zxros', 'ZTE', 'ZXROS', 'ZXR10 交换机、路由器及承载网设备', '🟪'),
    ('maipu', 'Maipu', 'MyPower', 'MyPower S/NSS 系列交换机及 MP 系列路由器', '⬛'),
    ('dptech_conplat', 'DPtech', 'ConPlat', '迪普 ConPlat 交换机与路由平台', '🟧'),
    ('dptech_conplat_fw', 'DPtech', 'ConPlat FW', '迪普 ConPlat 防火墙平台', '🟥'),
]
PLATFORMS = {k: {"vendor": v, "name": n, "description": d, "icon": i} for k, v, n, d, i in _PLATFORM_SPECS}
PLATFORM_SAVE_COMMANDS: dict[str, str | None] = {
    'cisco_ios': 'write memory', 'cisco_nxos': 'copy running-config startup-config', 'cisco_iosxr': None,
    'huawei_vrp': 'save force', 'h3c_comware': 'save force', 'arista_eos': 'write memory',
    'juniper_junos': None, 'ruijie_rgos': 'write', 'zte_zxros': 'write',
    'maipu': None, 'dptech_conplat': None, 'dptech_conplat_fw': None,
    'dptech_ios': None,
}
_SHOW_RUNNING_KEYS = ['cisco_ios', 'cisco_nxos', 'cisco_iosxr', 'huawei_vrp', 'h3c_comware', 'arista_eos', 'juniper_junos', 'ruijie_rgos', 'zte_zxros', 'maipu', 'dptech_conplat', 'dptech_conplat_fw', 'dptech_ios']
_SHOW_RUNNING_OVERRIDES = {'huawei_vrp': 'display current-configuration', 'h3c_comware': 'display current-configuration', 'juniper_junos': 'show configuration'}
PLATFORM_SHOW_RUNNING: dict[str, str] = {k: _SHOW_RUNNING_OVERRIDES.get(k, "show running-config") for k in _SHOW_RUNNING_KEYS}

def _ph(pre=(), exe=(), post=_SAME, rb=()):
    pre_l = list(pre)
    return {"pre_check": pre_l, "execute": list(exe), "post_check": list(pre_l) if post is _SAME else list(post), "rollback": list(rb)}

def _delta(base: dict, *, pre=None, exe=None, post=None, rb=None) -> dict:
    out = {k: list(v) for k, v in base.items()}
    if pre is not None: out["pre_check"] = list(pre)
    if exe is not None: out["execute"] = list(exe)
    if post is not None: out["post_check"] = list(out["pre_check"]) if post is _SAME else list(post)
    if rb is not None: out["rollback"] = list(rb)
    return out

def _ro(iface, lldp, mac, arp, route, tail, *, xcvr=True):
    cmds = ["show version", iface, "show ip interface brief", lldp, "show vlan", mac, arp, route, "show ntp status"]
    if xcvr: cmds.append({"action_code": "get_transceivers"})
    cmds.extend(tail)
    return _ph(cmds, post=())

def _var(key, label, typ="text", req=True, ph="", *, options=None, hints=None):
    v = {"key": key, "label": label, "type": typ, "required": req}
    if options is not None: v["options"] = options
    v["placeholder"] = ph
    if hints is not None: v["platform_hints"] = hints
    return v

def _build_phases(specs: list[tuple]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for spec in specs:
        plat = spec[0]
        if isinstance(spec[1], str):
            out[plat] = _delta(out[spec[1]], **(spec[2] if len(spec) > 2 else {}))
        else:
            out[plat] = spec[1]
    return out

def _sc(sid, name, name_zh, desc, desc_zh, cat, icon, risk, vars_, phases):
    pp = _build_phases(phases) if isinstance(phases, list) else phases
    plats = list(pp.keys())
    return {"id": sid, "name": name, "name_zh": name_zh, "description": desc, "description_zh": desc_zh, "category": cat, "icon": icon, "risk": risk, "supported_platforms": plats, "default_platform": plats[0], "variables": vars_, "platform_phases": pp}
BUILTIN_SCENARIOS = [
    _sc('domestic-readonly-inspection', 'Domestic Platform Read-only Inspection', '国产平台只读巡检', 'Collect vendor-specific operational facts without changing device configuration', '按厂商平台采集基础运行信息，不进入配置模式、不修改设备配置', 'Operations', '🧭', 'low', [
    ], [
        ("ruijie_rgos", _ro("show interface status", "show lldp neighbors", "show mac-address-table", "show arp", "show ip route", ["show logging", "show cpu", "show memory", "show clock"])),
        ("zte_zxros", _ro("show interface brief", "show lldp neighbor", "show mac table", "show arp", "show ip forwarding route", ["show logging buffer almlog", "show fan", "show power", "show temperature detail", "show clock"])),
        ("maipu", _ro("show interface switchport brief", "show lldp neighbors", "show mac-address all", "show arp", "show ip route", ["show environment", "show system fan", "show system power", "show clock"])),
        ("dptech_conplat", _ro("show interface status", "show lldp neighbors", "show mac-address-table", "show arp all", "show ip route", ["show environment", "show logging operlog recent", "show clock"], xcvr=False)),
        ("dptech_conplat_fw", "dptech_conplat"),
    ]),
    _sc('vlan-provision', 'VLAN Provisioning', 'VLAN 上线', 'Create VLAN, assign to interfaces, verify MAC table', '创建 VLAN、分配接口、验证 MAC 表', 'L2', '🏷️', 'low', [
        _var('vlan_id', 'VLAN ID', 'number', True, '100'),
        _var('vlan_name', 'VLAN Name', 'text', True, 'USERS_VLAN'),
        _var('interfaces', 'Interfaces (comma-sep)', 'text', False, 'GigabitEthernet0/0/1', hints={'cisco_ios': 'GigabitEthernet0/0/1,GigabitEthernet0/0/2', 'cisco_nxos': 'Ethernet1/1,Ethernet1/2', 'huawei_vrp': 'GE0/0/1,GE0/0/2', 'h3c_comware': 'GE1/0/1,GE1/0/2', 'arista_eos': 'Ethernet1,Ethernet2', 'juniper_junos': 'ge-0/0/0,ge-0/0/1'}),
    ], [
        ('cisco_ios', _ph(['show vlan brief', 'show interfaces trunk'], exe=['vlan {{vlan_id}}', ' name {{vlan_name}}', "{% if interfaces %}{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n switchport mode access\n switchport access vlan {{vlan_id}}\n{% endfor %}{% endif %}"], post=['show vlan id {{vlan_id}}', 'show mac address-table vlan {{vlan_id}}'], rb=['no vlan {{vlan_id}}'])),
        ('cisco_nxos', 'cisco_ios', {'pre': ['show vlan brief', 'show interface trunk'], 'exe': ['vlan {{vlan_id}}', ' name {{vlan_name}}', "{% if interfaces %}{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n switchport\n switchport mode access\n switchport access vlan {{vlan_id}}\n no shutdown\n{% endfor %}{% endif %}"]}),
        ('huawei_vrp', _ph(['display vlan', 'display port vlan'], exe=['vlan {{vlan_id}}', ' description {{vlan_name}}', ' quit', "{% if interfaces %}{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n port link-type access\n port default vlan {{vlan_id}}\n quit\n{% endfor %}{% endif %}"], post=['display vlan {{vlan_id}}', 'display mac-address vlan {{vlan_id}}'], rb=['undo vlan {{vlan_id}}'])),
        ('h3c_comware', 'huawei_vrp', {'pre': ['display vlan all', 'display interface brief'], 'exe': ['vlan {{vlan_id}}', ' description {{vlan_name}}', ' quit', "{% if interfaces %}{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n port link-type access\n port access vlan {{vlan_id}}\n quit\n{% endfor %}{% endif %}"]}),
        ('arista_eos', 'cisco_ios', {'pre': ['show vlan', 'show interfaces trunk'], 'post': ['show vlan {{vlan_id}}', 'show mac address-table vlan {{vlan_id}}']}),
        ('juniper_junos', _ph(['show vlans', 'show ethernet-switching table'], exe=['set vlans {{vlan_name}} vlan-id {{vlan_id}}', "{% if interfaces %}{% for intf in interfaces.split(',') %}set interfaces {{intf.strip()}} unit 0 family ethernet-switching interface-mode access\nset interfaces {{intf.strip()}} unit 0 family ethernet-switching vlan members {{vlan_name}}\n{% endfor %}{% endif %}"], post=['show vlans {{vlan_name}}', 'show ethernet-switching table vlan-name {{vlan_name}}'], rb=['delete vlans {{vlan_name}}'])),
    ]),
    _sc('bgp-neighbor', 'BGP Neighbor Setup', 'BGP 邻居配置', 'Configure BGP peer, verify session establishment', '配置 BGP 邻居、验证会话建立', 'L3', '🌐', 'high', [
        _var('bgp_as', 'Local AS', 'number', True, '65001'),
        _var('neighbor_ip', 'Neighbor IP', 'text', True, '10.0.0.2'),
        _var('remote_as', 'Remote AS', 'number', True, '65002'),
        _var('description', 'Description', 'text', False, 'Uplink to Core'),
    ], [
        ('cisco_ios', _ph(['show ip bgp summary', 'show ip route summary'], exe=['router bgp {{bgp_as}}', ' neighbor {{neighbor_ip}} remote-as {{remote_as}}', '{% if description %} neighbor {{neighbor_ip}} description {{description}}{% endif %}', ' address-family ipv4 unicast', '  neighbor {{neighbor_ip}} activate'], post=['show ip bgp summary', 'show ip bgp neighbors {{neighbor_ip}}'], rb=['router bgp {{bgp_as}}', ' no neighbor {{neighbor_ip}}'])),
        ('cisco_nxos', 'cisco_ios', {'exe': ['router bgp {{bgp_as}}', ' neighbor {{neighbor_ip}}', '  remote-as {{remote_as}}', '{% if description %}  description {{description}}{% endif %}', '  address-family ipv4 unicast']}),
        ('cisco_iosxr', _ph(['show bgp ipv4 unicast summary', 'show route summary'], exe=['router bgp {{bgp_as}}', ' neighbor {{neighbor_ip}}', '  remote-as {{remote_as}}', '{% if description %}  description {{description}}{% endif %}', '  address-family ipv4 unicast', '  commit'], post=['show bgp ipv4 unicast summary', 'show bgp ipv4 unicast neighbors {{neighbor_ip}}'], rb=['router bgp {{bgp_as}}', ' no neighbor {{neighbor_ip}}', ' commit'])),
        ('huawei_vrp', _ph(['display bgp peer', 'display ip routing-table statistics'], exe=['bgp {{bgp_as}}', ' peer {{neighbor_ip}} as-number {{remote_as}}', '{% if description %} peer {{neighbor_ip}} description {{description}}{% endif %}', ' address-family ipv4 unicast', '  peer {{neighbor_ip}} enable', ' quit', ' quit'], post=['display bgp peer {{neighbor_ip}} verbose', 'display bgp routing-table'], rb=['bgp {{bgp_as}}', ' undo peer {{neighbor_ip}}', ' quit'])),
        ('h3c_comware', 'huawei_vrp', {'pre': ['display bgp peer ipv4 unicast', 'display ip routing-table statistics'], 'post': ['display bgp peer {{neighbor_ip}} verbose', 'display bgp routing-table ipv4']}),
        ('arista_eos', 'cisco_ios', {'exe': ['router bgp {{bgp_as}}', ' neighbor {{neighbor_ip}} remote-as {{remote_as}}', '{% if description %} neighbor {{neighbor_ip}} description {{description}}{% endif %}', ' neighbor {{neighbor_ip}} activate']}),
        ('juniper_junos', _ph(['show bgp summary', 'show route summary'], exe=['set routing-options autonomous-system {{bgp_as}}', 'set protocols bgp group EBGP type external', 'set protocols bgp group EBGP neighbor {{neighbor_ip}} peer-as {{remote_as}}', '{% if description %}set protocols bgp group EBGP neighbor {{neighbor_ip}} description "{{description}}"{% endif %}'], post=['show bgp summary', 'show bgp neighbor {{neighbor_ip}}'], rb=['delete protocols bgp group EBGP neighbor {{neighbor_ip}}'])),
    ]),
    _sc('acl-update', 'ACL Rule Update', 'ACL 规则变更', 'Modify access-list, verify with show commands', '修改 ACL 规则、验证生效结果', 'Security', '🔒', 'high', [
        _var('acl_name', 'ACL Name/Number', 'text', True, '101', hints={'cisco_ios': '101 or BLOCK_LIST', 'cisco_nxos': 'BLOCK_LIST', 'huawei_vrp': 'BLOCK_LIST', 'h3c_comware': 'BLOCK_LIST', 'arista_eos': 'BLOCK_LIST', 'juniper_junos': 'BLOCK-FILTER'}),
        _var('acl_rules', 'ACL Rules (one per line)', 'textarea', True, 'permit ip 10.0.0.0 0.0.0.255 any\ndeny ip any any log', hints={'cisco_ios': 'permit ip 10.0.0.0 0.0.0.255 any\ndeny ip any any log', 'cisco_nxos': 'permit ip 10.0.0.0/24 any\ndeny ip any any', 'huawei_vrp': 'rule 5 permit ip source 10.0.0.0 0.0.0.255\nrule 10 deny ip', 'h3c_comware': 'rule 5 permit ip source 10.0.0.0 0.0.0.255\nrule 10 deny ip', 'arista_eos': 'permit ip 10.0.0.0/24 any\ndeny ip any any log', 'juniper_junos': 'set term ALLOW from source-address 10.0.0.0/24\nset term ALLOW then accept\nset term DEFAULT then discard'}),
    ], [
        ('cisco_ios', _ph(['show access-lists {{acl_name}}', 'show ip interface brief'], exe=['ip access-list extended {{acl_name}}', '{{acl_rules}}'], post=['show access-lists {{acl_name}}'], rb=['no ip access-list extended {{acl_name}}'])),
        ('cisco_nxos', 'cisco_ios', {'exe': ['ip access-list {{acl_name}}', '{{acl_rules}}'], 'rb': ['no ip access-list {{acl_name}}']}),
        ('huawei_vrp', _ph(['display acl name {{acl_name}}', 'display acl all'], exe=['acl name {{acl_name}} advance', '{{acl_rules}}', ' quit'], post=['display acl name {{acl_name}}'], rb=['undo acl name {{acl_name}}'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['acl advanced name {{acl_name}}', '{{acl_rules}}', ' quit']}),
        ('arista_eos', 'cisco_nxos'),
        ('juniper_junos', _ph(['show firewall filter {{acl_name}}', 'show firewall'], exe=["{% for line in acl_rules.split('\\n') %}set firewall family inet filter {{acl_name}} {{line.strip()}}\n{% endfor %}"], post=['show firewall filter {{acl_name}}'], rb=['delete firewall family inet filter {{acl_name}}'])),
    ]),
    _sc('interface-shutdown', 'Interface Shutdown/Recovery', '接口批量 Shutdown/恢复', 'Batch shutdown or no shutdown interfaces for isolation', '批量关闭或恢复接口，用于故障隔离应急', 'Operations', '🔌', 'medium', [
        _var('interfaces', 'Interfaces (comma-sep)', 'text', True, 'GigabitEthernet0/0/1', hints={'cisco_ios': 'GigabitEthernet0/0/1,GigabitEthernet0/0/2', 'cisco_nxos': 'Ethernet1/1,Ethernet1/2', 'cisco_iosxr': 'GigabitEthernet0/0/0/1,GigabitEthernet0/0/0/2', 'huawei_vrp': 'GE0/0/1,GE0/0/2', 'h3c_comware': 'GE1/0/1,GE1/0/2', 'arista_eos': 'Ethernet1,Ethernet2', 'juniper_junos': 'ge-0/0/0,ge-0/0/1'}),
        _var('action', 'Action', 'select', True, 'shutdown', options=['shutdown', 'no shutdown']),
    ], [
        ('cisco_ios', _ph(["{% for intf in interfaces.split(',') %}show interfaces {{intf.strip()}}\n{% endfor %}"], exe=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {{action}}\n{% endfor %}"], rb=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {% if action == 'shutdown' %}no shutdown{% else %}shutdown{% endif %}\n{% endfor %}"])),
        ('cisco_nxos', 'cisco_ios', {'pre': ["{% for intf in interfaces.split(',') %}show interface {{intf.strip()}}\n{% endfor %}"], 'post': _SAME}),
        ('cisco_iosxr', _ph(["{% for intf in interfaces.split(',') %}show interfaces {{intf.strip()}} brief\n{% endfor %}"], exe=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {{action}}\n{% endfor %}", 'commit'], rb=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {% if action == 'shutdown' %}no shutdown{% else %}shutdown{% endif %}\n{% endfor %}", 'commit'])),
        ('huawei_vrp', _ph(["{% for intf in interfaces.split(',') %}display interface {{intf.strip()}} brief\n{% endfor %}"], exe=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {% if action == 'shutdown' %}shutdown{% else %}undo shutdown{% endif %}\n quit\n{% endfor %}"], rb=["{% for intf in interfaces.split(',') %}interface {{intf.strip()}}\n {% if action == 'shutdown' %}undo shutdown{% else %}shutdown{% endif %}\n quit\n{% endfor %}"])),
        ('h3c_comware', 'huawei_vrp'),
        ('arista_eos', 'cisco_ios'),
        ('juniper_junos', _ph(["{% for intf in interfaces.split(',') %}show interfaces {{intf.strip()}} terse\n{% endfor %}"], exe=["{% for intf in interfaces.split(',') %}{% if action == 'shutdown' %}set interfaces {{intf.strip()}} disable{% else %}delete interfaces {{intf.strip()}} disable{% endif %}\n{% endfor %}"], rb=["{% for intf in interfaces.split(',') %}{% if action == 'shutdown' %}delete interfaces {{intf.strip()}} disable{% else %}set interfaces {{intf.strip()}} disable{% endif %}\n{% endfor %}"])),
    ]),
    _sc('ntp-config', 'NTP Server Configuration', 'NTP 服务器配置', 'Configure NTP servers and verify synchronization', '配置 NTP 服务器并验证同步状态', 'Operations', '⏰', 'low', [
        _var('ntp_server', 'NTP Server IP', 'text', True, '10.0.0.1'),
        _var('ntp_server2', 'Backup NTP Server', 'text', False, '10.0.0.2'),
    ], [
        ('cisco_ios', _ph(['show ntp status', 'show ntp associations'], exe=['ntp server {{ntp_server}} prefer', '{% if ntp_server2 %}ntp server {{ntp_server2}}{% endif %}'], rb=['no ntp server {{ntp_server}}', '{% if ntp_server2 %}no ntp server {{ntp_server2}}{% endif %}'])),
        ('cisco_nxos', 'cisco_ios', {'pre': ['show ntp peer-status', 'show ntp peers'], 'post': _SAME}),
        ('cisco_iosxr', 'cisco_ios', {'exe': ['ntp server {{ntp_server}} prefer', '{% if ntp_server2 %}ntp server {{ntp_server2}}{% endif %}', 'commit'], 'rb': ['no ntp server {{ntp_server}}', '{% if ntp_server2 %}no ntp server {{ntp_server2}}{% endif %}', 'commit']}),
        ('huawei_vrp', _ph(['display ntp-service status', 'display ntp-service sessions'], exe=['ntp-service unicast-server {{ntp_server}} preferred', '{% if ntp_server2 %}ntp-service unicast-server {{ntp_server2}}{% endif %}'], rb=['undo ntp-service unicast-server {{ntp_server}}', '{% if ntp_server2 %}undo ntp-service unicast-server {{ntp_server2}}{% endif %}'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['ntp-service unicast-server {{ntp_server}} priority', '{% if ntp_server2 %}ntp-service unicast-server {{ntp_server2}}{% endif %}']}),
        ('arista_eos', 'cisco_ios'),
        ('juniper_junos', _ph(['show ntp associations', 'show ntp status'], exe=['set system ntp server {{ntp_server}} prefer', '{% if ntp_server2 %}set system ntp server {{ntp_server2}}{% endif %}'], rb=['delete system ntp server {{ntp_server}}', '{% if ntp_server2 %}delete system ntp server {{ntp_server2}}{% endif %}'])),
    ]),
    _sc('snmp-harden', 'SNMP Hardening', 'SNMP 安全加固', 'Remove default community, configure SNMPv3', '删除默认 community，配置 SNMPv3', 'Security', '🛡️', 'medium', [
        _var('old_community', 'Old Community (to remove)', 'text', False, 'public'),
        _var('snmpv3_user', 'SNMPv3 Username', 'text', True, 'netops_monitor'),
        _var('auth_pass', 'Auth Password'),
        _var('priv_pass', 'Privacy Password'),
    ], [
        ('cisco_ios', _ph(['show snmp community', 'show snmp user'], exe=['{% if old_community %}no snmp-server community {{old_community}}{% endif %}', 'snmp-server group NETOPS_GROUP v3 priv', 'snmp-server user {{snmpv3_user}} NETOPS_GROUP v3 auth sha {{auth_pass}} priv aes 128 {{priv_pass}}'], post=['show snmp community', 'show snmp user', 'show snmp group'], rb=['{% if old_community %}snmp-server community {{old_community}} RO{% endif %}', 'no snmp-server user {{snmpv3_user}} NETOPS_GROUP v3'])),
        ('cisco_nxos', _ph(['show snmp community', 'show snmp user'], exe=['{% if old_community %}no snmp-server community {{old_community}}{% endif %}', 'snmp-server user {{snmpv3_user}} auth sha {{auth_pass}} priv aes-128 {{priv_pass}}'], rb=['{% if old_community %}snmp-server community {{old_community}} ro{% endif %}', 'no snmp-server user {{snmpv3_user}}'])),
        ('huawei_vrp', _ph(['display snmp-agent community', 'display snmp-agent usm-user'], exe=['{% if old_community %}undo snmp-agent community {{old_community}}{% endif %}', 'snmp-agent group v3 NETOPS_GROUP privacy', 'snmp-agent usm-user v3 {{snmpv3_user}} NETOPS_GROUP authentication-mode sha {{auth_pass}} privacy-mode aes128 {{priv_pass}}'], post=['display snmp-agent community', 'display snmp-agent usm-user', 'display snmp-agent group'], rb=['{% if old_community %}snmp-agent community read {{old_community}}{% endif %}', 'undo snmp-agent usm-user v3 {{snmpv3_user}}'])),
        ('h3c_comware', 'huawei_vrp', {'post': _SAME}),
        ('arista_eos', 'cisco_ios', {'exe': ['{% if old_community %}no snmp-server community {{old_community}}{% endif %}', 'snmp-server group NETOPS_GROUP v3 priv', 'snmp-server user {{snmpv3_user}} NETOPS_GROUP v3 auth sha {{auth_pass}} priv aes {{priv_pass}}'], 'rb': ['{% if old_community %}snmp-server community {{old_community}} ro{% endif %}', 'no snmp-server user {{snmpv3_user}} NETOPS_GROUP v3']}),
        ('juniper_junos', _ph(['show snmp community', 'show snmp v3'], exe=['{% if old_community %}delete snmp community {{old_community}}{% endif %}', 'set snmp v3 usm local-engine user {{snmpv3_user}} authentication-sha authentication-key {{auth_pass}}', 'set snmp v3 usm local-engine user {{snmpv3_user}} privacy-aes128 privacy-key {{priv_pass}}', 'set snmp v3 vacm security-to-group security-model usm security-name {{snmpv3_user}} group NETOPS_GROUP', 'set snmp v3 vacm access group NETOPS_GROUP default-context-prefix security-model usm security-level privacy read-view ALL'], rb=['{% if old_community %}set snmp community {{old_community}} authorization read-only{% endif %}', 'delete snmp v3 usm local-engine user {{snmpv3_user}}'])),
    ]),
    _sc('static-route', 'Static Route Management', '静态路由管理', 'Add or remove static routes with verification', '添加/删除静态路由并验证路由表', 'L3', '🛤️', 'medium', [
        _var('network', 'Destination Network', 'text', True, '10.10.0.0'),
        _var('mask', 'Mask / Prefix-len', 'text', True, '255.255.255.0', hints={'cisco_ios': '255.255.255.0', 'cisco_nxos': '255.255.255.0', 'cisco_iosxr': '24 (prefix length)', 'huawei_vrp': '255.255.255.0 or 24', 'h3c_comware': '255.255.255.0 or 24', 'arista_eos': '255.255.255.0', 'juniper_junos': '24 (prefix length)'}),
        _var('next_hop', 'Next Hop IP', 'text', True, '10.0.0.1'),
        _var('description', 'Description', 'text', False, 'To Branch Office'),
    ], [
        ('cisco_ios', _ph(['show ip route {{network}}', 'show ip route summary'], exe=['ip route {{network}} {{mask}} {{next_hop}}{% if description %} name {{description}}{% endif %}'], post=['show ip route {{network}}', 'ping {{network}} repeat 3'], rb=['no ip route {{network}} {{mask}} {{next_hop}}'])),
        ('cisco_nxos', _ph(['show ip route {{network}}', 'show ip route summary'], exe=['ip route {{network}}/{{mask}} {{next_hop}}{% if description %} name {{description}}{% endif %}'], post=['show ip route {{network}}', 'ping {{network}} count 3'], rb=['no ip route {{network}}/{{mask}} {{next_hop}}'])),
        ('cisco_iosxr', _ph(['show route {{network}}/{{mask}}', 'show route summary'], exe=['router static address-family ipv4 unicast {{network}}/{{mask}} {{next_hop}}{% if description %} description {{description}}{% endif %}', 'commit'], post=['show route {{network}}/{{mask}}', 'ping {{network}} count 3'], rb=['no router static address-family ipv4 unicast {{network}}/{{mask}} {{next_hop}}', 'commit'])),
        ('huawei_vrp', _ph(['display ip routing-table {{network}}', 'display ip routing-table statistics'], exe=['ip route-static {{network}} {{mask}} {{next_hop}}{% if description %} description {{description}}{% endif %}'], post=['display ip routing-table {{network}}', 'ping -c 3 {{network}}'], rb=['undo ip route-static {{network}} {{mask}} {{next_hop}}'])),
        ('h3c_comware', 'huawei_vrp'),
        ('arista_eos', 'cisco_ios'),
        ('juniper_junos', _ph(['show route {{network}}/{{mask}}', 'show route summary'], exe=['set routing-options static route {{network}}/{{mask}} next-hop {{next_hop}}', '{% if description %}set routing-options static route {{network}}/{{mask}} no-readvertise{% endif %}'], post=['show route {{network}}/{{mask}}', 'ping {{network}} count 3 rapid'], rb=['delete routing-options static route {{network}}/{{mask}}'])),
    ]),
    _sc('ospf-config', 'OSPF Neighbor Configuration', 'OSPF 邻居配置', 'Configure OSPF area and interface, verify adjacency', '配置 OSPF 区域和接口、验证邻居关系', 'L3', '🔗', 'high', [
        _var('process_id', 'Process ID', 'number', True, '1'),
        _var('area_id', 'Area ID', 'text', True, '0'),
        _var('network', 'Network', 'text', True, '10.0.0.0', hints={'cisco_ios': '10.0.0.0', 'cisco_nxos': '10.0.0.0/24 (interface-level)', 'huawei_vrp': '10.0.0.0', 'juniper_junos': 'ge-0/0/0.0 (interface)'}),
        _var('wildcard', 'Wildcard / Prefix', 'text', True, '0.0.0.255', hints={'cisco_ios': '0.0.0.255', 'cisco_nxos': 'Ethernet1/1 (interface name)', 'cisco_iosxr': '0.0.0.255', 'huawei_vrp': '0.0.0.255', 'h3c_comware': '0.0.0.255', 'arista_eos': '0.0.0.255', 'juniper_junos': 'interface name if needed'}),
    ], [
        ('cisco_ios', _ph(['show ip ospf neighbor', 'show ip ospf interface brief'], exe=['router ospf {{process_id}}', ' network {{network}} {{wildcard}} area {{area_id}}'], post=['show ip ospf neighbor', 'show ip ospf interface brief', 'show ip route ospf'], rb=['router ospf {{process_id}}', ' no network {{network}} {{wildcard}} area {{area_id}}'])),
        ('cisco_nxos', _ph(['show ip ospf neighbors', 'show ip ospf interface brief'], exe=['router ospf {{process_id}}', 'interface {{wildcard}}', ' ip router ospf {{process_id}} area {{area_id}}'], post=['show ip ospf neighbors', 'show ip ospf interface brief', 'show ip route ospf'], rb=['interface {{wildcard}}', ' no ip router ospf {{process_id}} area {{area_id}}'])),
        ('cisco_iosxr', _ph(['show ospf neighbor', 'show ospf interface brief'], exe=['router ospf {{process_id}}', ' area {{area_id}}', '  interface {{network}}', '  commit'], post=['show ospf neighbor', 'show ospf interface brief', 'show route ospf'], rb=['router ospf {{process_id}}', ' area {{area_id}}', '  no interface {{network}}', ' commit'])),
        ('huawei_vrp', _ph(['display ospf peer', 'display ospf interface all'], exe=['ospf {{process_id}}', ' area {{area_id}}', '  network {{network}} {{wildcard}}', ' quit', ' quit'], post=['display ospf peer', 'display ospf interface all', 'display ospf routing'], rb=['ospf {{process_id}}', ' area {{area_id}}', '  undo network {{network}} {{wildcard}}', ' quit', ' quit'])),
        ('h3c_comware', 'huawei_vrp', {'pre': ['display ospf peer', 'display ospf interface'], 'post': ['display ospf peer', 'display ospf interface', 'display ospf routing']}),
        ('arista_eos', 'cisco_ios'),
        ('juniper_junos', _ph(['show ospf neighbor', 'show ospf interface'], exe=['set protocols ospf area {{area_id}} interface {{network}}'], post=['show ospf neighbor', 'show ospf interface', 'show route protocol ospf'], rb=['delete protocols ospf area {{area_id}} interface {{network}}'])),
    ]),
    _sc('syslog-config', 'Syslog Server Configuration', 'Syslog 日志服务器配置', 'Configure remote syslog server and facility level', '配置远程 Syslog 服务器和日志级别', 'Operations', '📋', 'low', [
        _var('syslog_server', 'Syslog Server IP', 'text', True, '10.0.0.100'),
        _var('severity', 'Severity Level', 'select', True, 'informational', options=['informational', 'notifications', 'warnings', 'errors']),
    ], [
        ('cisco_ios', _ph(['show logging'], exe=['logging host {{syslog_server}}', 'logging trap {{severity}}', 'logging source-interface Loopback0'], rb=['no logging host {{syslog_server}}'])),
        ('cisco_nxos', _ph(['show logging server'], exe=['logging server {{syslog_server}} 6 facility local7', 'logging level local7 {{severity}}'], rb=['no logging server {{syslog_server}}'])),
        ('huawei_vrp', _ph(['display info-center'], exe=['info-center loghost {{syslog_server}} channel loghost', 'info-center loghost {{syslog_server}} level {{severity}}'], rb=['undo info-center loghost {{syslog_server}}'])),
        ('h3c_comware', 'huawei_vrp'),
        ('arista_eos', 'cisco_ios', {'exe': ['logging host {{syslog_server}}', 'logging trap {{severity}}']}),
        ('juniper_junos', _ph(['show system syslog'], exe=['set system syslog host {{syslog_server}} any {{severity}}', 'set system syslog host {{syslog_server}} port 514'], rb=['delete system syslog host {{syslog_server}}'])),
    ]),
    _sc('trunk-config', 'Trunk Port Configuration', 'Trunk 端口配置', 'Configure 802.1Q trunk ports and allowed VLAN list', '配置 802.1Q Trunk 端口及允许的 VLAN 列表', 'L2', '🔀', 'medium', [
        _var('interface', 'Interface', 'text', True, 'GigabitEthernet0/1', hints={'cisco_ios': 'GigabitEthernet0/1', 'cisco_nxos': 'Ethernet1/1', 'huawei_vrp': 'GE0/0/1', 'h3c_comware': 'GE1/0/1', 'arista_eos': 'Ethernet1'}),
        _var('allowed_vlans', 'Allowed VLANs', 'text', True, '10,20,30-50'),
        _var('native_vlan', 'Native VLAN (optional)', 'number', False, '1'),
    ], [
        ('cisco_ios', _ph(['show interfaces {{interface}} trunk', 'show vlan brief'], exe=['interface {{interface}}', ' switchport mode trunk', ' switchport trunk encapsulation dot1q', ' switchport trunk allowed vlan {{allowed_vlans}}', '{% if native_vlan %} switchport trunk native vlan {{native_vlan}}{% endif %}', ' no shutdown'], post=['show interfaces {{interface}} trunk', 'show interfaces {{interface}} status'], rb=['interface {{interface}}', ' switchport mode access', ' no switchport trunk allowed vlan'])),
        ('cisco_nxos', _ph(['show interface {{interface}} trunk', 'show vlan brief'], exe=['interface {{interface}}', ' switchport', ' switchport mode trunk', ' switchport trunk allowed vlan {{allowed_vlans}}', '{% if native_vlan %} switchport trunk native vlan {{native_vlan}}{% endif %}', ' no shutdown'], post=['show interface {{interface}} trunk', 'show interface {{interface}} status'], rb=['interface {{interface}}', ' switchport mode access', ' no switchport trunk allowed vlan'])),
        ('huawei_vrp', _ph(['display interface {{interface}} brief', 'display port vlan'], exe=['interface {{interface}}', ' port link-type trunk', ' port trunk allow-pass vlan {{allowed_vlans}}', '{% if native_vlan %} port trunk pvid vlan {{native_vlan}}{% endif %}', ' undo shutdown', ' quit'], post=['display interface {{interface}} brief', 'display port vlan {{interface}}'], rb=['interface {{interface}}', ' port link-type access', ' undo port trunk allow-pass vlan', ' quit'])),
        ('h3c_comware', _ph(['display interface {{interface}} brief', 'display port trunk'], exe=['interface {{interface}}', ' port link-type trunk', ' port trunk permit vlan {{allowed_vlans}}', '{% if native_vlan %} port trunk pvid vlan {{native_vlan}}{% endif %}', ' undo shutdown', ' quit'], rb=['interface {{interface}}', ' port link-type access', ' undo port trunk permit vlan', ' quit'])),
        ('arista_eos', 'cisco_ios', {'exe': ['interface {{interface}}', ' switchport mode trunk', ' switchport trunk allowed vlan {{allowed_vlans}}', '{% if native_vlan %} switchport trunk native vlan {{native_vlan}}{% endif %}', ' no shutdown']}),
    ]),
    _sc('intf-ip-config', 'Interface IP Configuration', '接口 IP 地址配置', 'Configure IP address on routed interface or SVI', '配置三层接口或 SVI 的 IP 地址', 'L3', '🌍', 'medium', [
        _var('interface', 'Interface', 'text', True, 'GigabitEthernet0/0', hints={'cisco_ios': 'GigabitEthernet0/0 or Vlan10', 'cisco_nxos': 'Ethernet1/1 or Vlan10', 'cisco_iosxr': 'GigabitEthernet0/0/0/0', 'huawei_vrp': 'GE0/0/0 or Vlanif10', 'h3c_comware': 'GE1/0/0 or Vlan-interface10', 'arista_eos': 'Ethernet1 or Vlan10', 'juniper_junos': 'ge-0/0/0.0'}),
        _var('ip_address', 'IP Address', 'text', True, '192.168.1.1'),
        _var('subnet_mask', 'Subnet Mask / Prefix', 'text', True, '255.255.255.0', hints={'cisco_ios': '255.255.255.0', 'cisco_nxos': '255.255.255.0', 'cisco_iosxr': '24', 'huawei_vrp': '255.255.255.0', 'h3c_comware': '255.255.255.0', 'arista_eos': '255.255.255.0', 'juniper_junos': '24'}),
        _var('description', 'Description', 'text', False, 'Uplink to Core'),
    ], [
        ('cisco_ios', _ph(['show interfaces {{interface}}', 'show ip interface {{interface}}'], exe=['interface {{interface}}', '{% if description %} description {{description}}{% endif %}', ' ip address {{ip_address}} {{subnet_mask}}', ' no shutdown'], post=['show ip interface {{interface}}', 'ping {{ip_address}} repeat 3'], rb=['interface {{interface}}', ' no ip address'])),
        ('cisco_nxos', _ph(['show interface {{interface}}', 'show ip interface {{interface}}'], exe=['interface {{interface}}', ' no switchport', '{% if description %} description {{description}}{% endif %}', ' ip address {{ip_address}} {{subnet_mask}}', ' no shutdown'], post=['show ip interface {{interface}}', 'ping {{ip_address}} count 3'], rb=['interface {{interface}}', ' no ip address'])),
        ('cisco_iosxr', _ph(['show interfaces {{interface}}', 'show ipv4 interface {{interface}}'], exe=['interface {{interface}}', '{% if description %} description {{description}}{% endif %}', ' ipv4 address {{ip_address}}/{{subnet_mask}}', ' no shutdown', ' commit'], post=['show ipv4 interface {{interface}}', 'ping {{ip_address}} count 3'], rb=['interface {{interface}}', ' no ipv4 address', ' commit'])),
        ('huawei_vrp', _ph(['display interface {{interface}}', 'display ip interface {{interface}}'], exe=['interface {{interface}}', '{% if description %} description {{description}}{% endif %}', ' ip address {{ip_address}} {{subnet_mask}}', ' undo shutdown', ' quit'], post=['display ip interface {{interface}}', 'ping -c 3 {{ip_address}}'], rb=['interface {{interface}}', ' undo ip address', ' quit'])),
        ('h3c_comware', 'huawei_vrp'),
        ('arista_eos', 'cisco_ios', {'exe': ['interface {{interface}}', '{% if description %} description {{description}}{% endif %}', ' ip address {{ip_address}}/{{subnet_mask}}', ' no shutdown']}),
        ('juniper_junos', _ph(['show interfaces {{interface}}', 'show interfaces {{interface}} detail'], exe=['set interfaces {{interface}} unit 0 family inet address {{ip_address}}/{{subnet_mask}}', '{% if description %}set interfaces {{interface}} description "{{description}}"{% endif %}', 'delete interfaces {{interface}} disable'], post=['show interfaces {{interface}} terse', 'ping {{ip_address}} count 3 rapid'], rb=['delete interfaces {{interface}} unit 0 family inet address {{ip_address}}/{{subnet_mask}}'])),
    ]),
    _sc('port-security', 'Port Security', '端口安全配置', 'Enable port security on access interfaces to limit MAC addresses', '在接入端口启用端口安全，限制 MAC 地址数量', 'Security', '🔐', 'medium', [
        _var('interface', 'Interface', 'text', True, 'GigabitEthernet0/1', hints={'cisco_ios': 'GigabitEthernet0/1', 'cisco_nxos': 'Ethernet1/1', 'huawei_vrp': 'GE0/0/1', 'h3c_comware': 'GE1/0/1'}),
        _var('max_mac', 'Max MAC Addresses', 'number', True, '3'),
        _var('violation', 'Violation Action', 'select', True, 'shutdown', options=['shutdown', 'restrict', 'protect']),
    ], [
        ('cisco_ios', _ph(['show port-security interface {{interface}}', 'show mac address-table interface {{interface}}'], exe=['interface {{interface}}', ' switchport mode access', ' switchport port-security', ' switchport port-security maximum {{max_mac}}', ' switchport port-security violation {{violation}}', ' switchport port-security mac-address sticky'], post=['show port-security interface {{interface}}', 'show port-security'], rb=['interface {{interface}}', ' no switchport port-security', ' no switchport port-security maximum', ' no switchport port-security violation'])),
        ('cisco_nxos', _ph(['show port-security interface {{interface}}', 'show port-security'], exe=['interface {{interface}}', ' switchport', ' switchport mode access', ' switchport port-security', ' switchport port-security maximum {{max_mac}}', ' switchport port-security violation {{violation}}', ' switchport port-security mac-address sticky'], rb=['interface {{interface}}', ' no switchport port-security'])),
        ('huawei_vrp', _ph(['display port-security interface {{interface}}', 'display mac-address interface {{interface}}'], exe=['interface {{interface}}', ' port-security enable', ' port-security max-mac-num {{max_mac}}', " port-security action {% if violation == 'shutdown' %}shutdown{% elif violation == 'restrict' %}restrict{% else %}protect{% endif %}", ' quit'], post=['display port-security interface {{interface}}', 'display port-security'], rb=['interface {{interface}}', ' undo port-security enable', ' quit'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['interface {{interface}}', ' port-security enable', ' port-security max-mac-count {{max_mac}}', " port-security violation-mode {% if violation == 'shutdown' %}shutdown{% elif violation == 'restrict' %}restrict{% else %}protect{% endif %}", ' quit']}),
    ]),
    _sc('ssh-harden', 'SSH / Management Hardening', 'SSH 管理安全加固', 'Disable Telnet, enforce SSH v2, set timeout and retry limits', '禁用 Telnet、强制 SSH v2、设置超时和重试限制', 'Security', '🔑', 'medium', [
        _var('domain_name', 'Domain Name (for RSA key)', 'text', False, 'netops.local'),
        _var('ssh_timeout', 'SSH Timeout (seconds)', 'number', True, '60'),
        _var('max_retries', 'Max Auth Retries', 'number', True, '3'),
        _var('acl_name', 'Management ACL (optional)', 'text', False, 'MGMT_ACCESS'),
    ], [
        ('cisco_ios', _ph(['show ip ssh', 'show line vty 0 4'], exe=['{% if domain_name %}ip domain-name {{domain_name}}\ncrypto key generate rsa modulus 2048{% endif %}', 'ip ssh version 2', 'ip ssh time-out {{ssh_timeout}}', 'ip ssh authentication-retries {{max_retries}}', 'line vty 0 15', ' transport input ssh', ' exec-timeout {{ssh_timeout}} 0', ' login local', '{% if acl_name %} access-class {{acl_name}} in{% endif %}', 'no service telnet'], rb=['line vty 0 15', ' transport input telnet ssh', ' no exec-timeout'])),
        ('cisco_nxos', _ph(['show ssh server', 'show line'], exe=['ssh key rsa 2048', 'feature ssh', 'no feature telnet', 'ip ssh server session-limit 10'], post=['show ssh server', 'show feature'], rb=['feature telnet', 'no ip ssh server session-limit'])),
        ('huawei_vrp', _ph(['display ssh server status', 'display user-interface vty 0 4'], exe=['ssh server enable', 'ssh server timeout {{ssh_timeout}}', 'ssh server authentication-retries {{max_retries}}', 'user-interface vty 0 4', ' authentication-mode aaa', ' protocol inbound ssh', '{% if acl_name %} acl inbound {{acl_name}}{% endif %}', ' quit', 'undo telnet server enable'], post=['display ssh server status', 'display user-interface vty 0 4 verbose'], rb=['user-interface vty 0 4', ' protocol inbound all', ' quit', 'telnet server enable'])),
        ('h3c_comware', _ph(['display ssh server', 'display user-interface vty 0 4'], exe=['ssh server enable', 'ssh server timeout {{ssh_timeout}}', 'ssh server authentication-retries {{max_retries}}', 'user-interface vty 0 4', ' authentication-mode scheme', ' protocol inbound ssh', '{% if acl_name %} acl {{acl_name}} inbound{% endif %}', ' quit', 'undo telnet server enable'], rb=['user-interface vty 0 4', ' protocol inbound all', ' quit', 'telnet server enable'])),
        ('arista_eos', _ph(['show management ssh', 'show management telnet'], exe=['management ssh', ' idle-timeout {{ssh_timeout}}', ' authentication-retries {{max_retries}}', ' no shutdown', 'management telnet', ' shutdown'], rb=['management telnet', ' no shutdown'])),
        ('juniper_junos', _ph(['show system services', 'show system login'], exe=['set system services ssh protocol-version v2', 'set system services ssh connection-limit 10', 'set system services ssh rate-limit {{max_retries}}', 'delete system services telnet', 'delete system services ftp'], post=['show system services', 'show system connections'], rb=['set system services telnet', 'delete system services ssh protocol-version'])),
    ]),
    _sc('hsrp-vrrp', 'HSRP / VRRP Gateway Redundancy', 'HSRP/VRRP 网关冗余', 'Configure gateway redundancy protocol for high availability', '配置网关冗余协议，实现默认网关高可用', 'L3', '⚡', 'high', [
        _var('interface', 'Interface', 'text', True, 'Vlan10'),
        _var('group_id', 'Group ID', 'number', True, '10'),
        _var('virtual_ip', 'Virtual IP', 'text', True, '192.168.10.254'),
        _var('priority', 'Priority (default 100)', 'number', False, '110'),
        _var('preempt', 'Enable Preempt', 'select', True, 'yes', options=['yes', 'no']),
    ], [
        ('cisco_ios', _ph(['show standby brief', 'show interfaces {{interface}}'], exe=['interface {{interface}}', ' standby version 2', ' standby {{group_id}} ip {{virtual_ip}}', '{% if priority %} standby {{group_id}} priority {{priority}}{% endif %}', "{% if preempt == 'yes' %} standby {{group_id}} preempt{% endif %}", ' standby {{group_id}} timers 2 6'], post=['show standby brief', 'show standby {{group_id}}'], rb=['interface {{interface}}', ' no standby {{group_id}}'])),
        ('cisco_nxos', _ph(['show hsrp brief', 'show interface {{interface}}'], exe=['interface {{interface}}', ' hsrp version 2', ' hsrp {{group_id}}', '  ip {{virtual_ip}}', '{% if priority %}  priority {{priority}}{% endif %}', "{% if preempt == 'yes' %}  preempt{% endif %}", '  timers 2 6'], post=['show hsrp brief', 'show hsrp {{group_id}}'], rb=['interface {{interface}}', ' no hsrp {{group_id}}'])),
        ('huawei_vrp', _ph(['display vrrp brief', 'display interface {{interface}}'], exe=['interface {{interface}}', ' vrrp vrid {{group_id}} virtual-ip {{virtual_ip}}', '{% if priority %} vrrp vrid {{group_id}} priority {{priority}}{% endif %}', "{% if preempt == 'yes' %} vrrp vrid {{group_id}} preempt-mode timer delay 0{% endif %}", ' vrrp vrid {{group_id}} timer advertise 2', ' quit'], post=['display vrrp brief', 'display vrrp interface {{interface}} verbose'], rb=['interface {{interface}}', ' undo vrrp vrid {{group_id}}', ' quit'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['interface {{interface}}', ' vrrp vrid {{group_id}} virtual-ip {{virtual_ip}}', '{% if priority %} vrrp vrid {{group_id}} priority {{priority}}{% endif %}', "{% if preempt == 'yes' %} vrrp vrid {{group_id}} preempt-mode timer delay 0{% endif %}", ' quit']}),
        ('arista_eos', _ph(['show vrrp brief', 'show interfaces {{interface}}'], exe=['interface {{interface}}', ' vrrp {{group_id}} ip {{virtual_ip}}', '{% if priority %} vrrp {{group_id}} priority {{priority}}{% endif %}', "{% if preempt == 'yes' %} vrrp {{group_id}} preempt{% endif %}", ' vrrp {{group_id}} timers advertise 2'], post=['show vrrp brief', 'show vrrp interface {{interface}}'], rb=['interface {{interface}}', ' no vrrp {{group_id}}'])),
    ]),
    _sc('dhcp-pool', 'DHCP Pool Configuration', 'DHCP 地址池配置', 'Configure DHCP pool with gateway, DNS and lease time', '配置 DHCP 地址池，含网关、DNS 和租约时间', 'L3', '🏊', 'low', [
        _var('pool_name', 'Pool Name', 'text', True, 'VLAN10_POOL'),
        _var('network', 'Network', 'text', True, '192.168.10.0'),
        _var('mask', 'Subnet Mask', 'text', True, '255.255.255.0'),
        _var('gateway', 'Default Gateway', 'text', True, '192.168.10.1'),
        _var('dns_server', 'DNS Server', 'text', False, '8.8.8.8'),
        _var('lease_days', 'Lease Days', 'number', False, '7'),
        _var('exclude_start', 'Exclude Range Start', 'text', False, '192.168.10.1'),
        _var('exclude_end', 'Exclude Range End', 'text', False, '192.168.10.20'),
    ], [
        ('cisco_ios', _ph(['show ip dhcp pool', 'show ip dhcp binding'], exe=['{% if exclude_start %}ip dhcp excluded-address {{exclude_start}} {% if exclude_end %}{{exclude_end}}{% else %}{{exclude_start}}{% endif %}{% endif %}', 'ip dhcp pool {{pool_name}}', ' network {{network}} {{mask}}', ' default-router {{gateway}}', '{% if dns_server %} dns-server {{dns_server}}{% endif %}', '{% if lease_days %} lease {{lease_days}}{% else %} lease 7{% endif %}'], post=['show ip dhcp pool {{pool_name}}', 'show ip dhcp binding', 'show ip dhcp statistics'], rb=['no ip dhcp pool {{pool_name}}', '{% if exclude_start %}no ip dhcp excluded-address {{exclude_start}} {% if exclude_end %}{{exclude_end}}{% else %}{{exclude_start}}{% endif %}{% endif %}'])),
        ('cisco_nxos', _ph(['show ip dhcp relay statistics', 'show ip dhcp binding'], exe=['service dhcp', 'ip dhcp pool {{pool_name}}', ' network {{network}} {{mask}}', ' default-router {{gateway}}', '{% if dns_server %} dns-server {{dns_server}}{% endif %}', '{% if lease_days %} lease {{lease_days}}{% else %} lease 7{% endif %}'], post=['show ip dhcp binding', 'show ip dhcp statistics'], rb=['no ip dhcp pool {{pool_name}}'])),
        ('huawei_vrp', _ph(['display dhcp server pool all', 'display dhcp server statistics'], exe=['dhcp enable', 'ip pool {{pool_name}}', ' network {{network}} mask {{mask}}', ' gateway-list {{gateway}}', '{% if dns_server %} dns-list {{dns_server}}{% endif %}', '{% if lease_days %} lease day {{lease_days}}{% endif %}', '{% if exclude_start %} excluded-ip-address {{exclude_start}} {% if exclude_end %}{{exclude_end}}{% else %}{{exclude_start}}{% endif %}{% endif %}', ' quit'], post=['display dhcp server pool {{pool_name}}', 'display dhcp server statistics'], rb=['undo ip pool {{pool_name}}'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['dhcp server ip-pool {{pool_name}}', ' network {{network}} mask {{mask}}', ' gateway-list {{gateway}}', '{% if dns_server %} dns-list {{dns_server}}{% endif %}', '{% if lease_days %} expired day {{lease_days}}{% endif %}', '{% if exclude_start %} excluded-ip-address {{exclude_start}} {% if exclude_end %}{{exclude_end}}{% else %}{{exclude_start}}{% endif %}{% endif %}', ' quit'], 'rb': ['undo dhcp server ip-pool {{pool_name}}']}),
    ]),
    _sc('stp-security', 'STP Security Hardening', 'STP 安全加固', 'Enable BPDU Guard on access ports, Root Guard on uplinks', '接入端口开启 BPDU Guard，上行端口开启 Root Guard', 'L2', '🌲', 'medium', [
        _var('access_interfaces', 'Access Interfaces (BPDU Guard)', 'text', False, 'GigabitEthernet0/1,GigabitEthernet0/2', hints={'cisco_ios': 'GigabitEthernet0/1,GigabitEthernet0/2', 'cisco_nxos': 'Ethernet1/1,Ethernet1/2', 'huawei_vrp': 'GE0/0/1,GE0/0/2', 'h3c_comware': 'GE1/0/1,GE1/0/2'}),
        _var('uplink_interfaces', 'Uplink Interfaces (Root Guard)', 'text', False, 'GigabitEthernet0/24', hints={'cisco_ios': 'GigabitEthernet0/24', 'cisco_nxos': 'Ethernet1/48', 'huawei_vrp': 'GE0/0/24', 'h3c_comware': 'GE1/0/24'}),
    ], [
        ('cisco_ios', _ph(['show spanning-tree summary', 'show spanning-tree detail'], exe=['spanning-tree portfast bpduguard default', "{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n spanning-tree portfast\n spanning-tree bpduguard enable\n{% endfor %}{% endif %}", "{% if uplink_interfaces %}{% for intf in uplink_interfaces.split(',') %}interface {{intf.strip()}}\n spanning-tree guard root\n{% endfor %}{% endif %}"], post=['show spanning-tree summary', 'show spanning-tree inconsistentports'], rb=['no spanning-tree portfast bpduguard default', "{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n no spanning-tree bpduguard enable\n{% endfor %}{% endif %}", "{% if uplink_interfaces %}{% for intf in uplink_interfaces.split(',') %}interface {{intf.strip()}}\n no spanning-tree guard root\n{% endfor %}{% endif %}"])),
        ('cisco_nxos', 'cisco_ios', {'exe': ['spanning-tree portfast bpduguard default', "{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n spanning-tree port type edge\n spanning-tree bpduguard enable\n{% endfor %}{% endif %}", "{% if uplink_interfaces %}{% for intf in uplink_interfaces.split(',') %}interface {{intf.strip()}}\n spanning-tree guard root\n{% endfor %}{% endif %}"], 'rb': ['no spanning-tree portfast bpduguard default', "{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n no spanning-tree bpduguard enable\n{% endfor %}{% endif %}"]}),
        ('huawei_vrp', _ph(['display stp brief', 'display stp abnormal-port'], exe=["{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n stp edged-port enable\n stp bpdu-protection\n quit\n{% endfor %}{% endif %}", "{% if uplink_interfaces %}{% for intf in uplink_interfaces.split(',') %}interface {{intf.strip()}}\n stp root-protection\n quit\n{% endfor %}{% endif %}"], rb=["{% if access_interfaces %}{% for intf in access_interfaces.split(',') %}interface {{intf.strip()}}\n undo stp edged-port\n undo stp bpdu-protection\n quit\n{% endfor %}{% endif %}", "{% if uplink_interfaces %}{% for intf in uplink_interfaces.split(',') %}interface {{intf.strip()}}\n undo stp root-protection\n quit\n{% endfor %}{% endif %}"])),
        ('h3c_comware', 'huawei_vrp'),
    ]),
    _sc('aaa-radius', 'AAA / RADIUS Authentication', 'AAA / RADIUS 认证配置', 'Configure RADIUS server and AAA authentication for device login', '配置 RADIUS 服务器和 AAA 认证，用于设备登录统一认证', 'Security', '👤', 'high', [
        _var('radius_server', 'RADIUS Server IP', 'text', True, '10.0.0.100'),
        _var('radius_key', 'Shared Secret'),
        _var('radius_port_auth', 'Auth Port', 'number', False, '1812'),
        _var('radius_port_acct', 'Acct Port', 'number', False, '1813'),
        _var('local_fallback', 'Local Fallback', 'select', True, 'yes', options=['yes', 'no']),
    ], [
        ('cisco_ios', _ph(['show aaa servers', 'show radius server-group all'], exe=['radius server NETOPS_RADIUS', ' address ipv4 {{radius_server}} auth-port {% if radius_port_auth %}{{radius_port_auth}}{% else %}1812{% endif %} acct-port {% if radius_port_acct %}{{radius_port_acct}}{% else %}1813{% endif %}', ' key 0 {{radius_key}}', 'aaa group server radius NETOPS_GROUP', ' server name NETOPS_RADIUS', "aaa authentication login default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}", "aaa authorization exec default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}", 'aaa accounting exec default start-stop group NETOPS_GROUP'], post=['show aaa servers', 'test aaa group NETOPS_GROUP admin admin legacy'], rb=['no aaa authentication login default', 'no aaa authorization exec default', 'no radius server NETOPS_RADIUS', 'aaa authentication login default local'])),
        ('cisco_nxos', _ph(['show aaa servers', 'show radius-server'], exe=['radius-server host {{radius_server}} auth-port {% if radius_port_auth %}{{radius_port_auth}}{% else %}1812{% endif %} acct-port {% if radius_port_acct %}{{radius_port_acct}}{% else %}1813{% endif %} key 0 {{radius_key}}', 'aaa group server radius NETOPS_GROUP', ' server {{radius_server}}', "aaa authentication login default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}", "aaa authorization exec default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}"], rb=['no aaa authentication login default', 'no radius-server host {{radius_server}}', 'aaa authentication login default local'])),
        ('huawei_vrp', _ph(['display radius-server configuration all', 'display aaa configuration'], exe=['radius-server template NETOPS_RADIUS', ' radius-server authentication {{radius_server}} {% if radius_port_auth %}{{radius_port_auth}}{% else %}1812{% endif %} weight 80', ' radius-server accounting {{radius_server}} {% if radius_port_acct %}{{radius_port_acct}}{% else %}1813{% endif %} weight 80', ' radius-server shared-key cipher {{radius_key}}', ' quit', 'aaa', ' authentication-scheme NETOPS_AUTH', "  authentication-mode radius{% if local_fallback == 'yes' %} local{% endif %}", '  quit', ' domain default', '  authentication-scheme NETOPS_AUTH', '  radius-server NETOPS_RADIUS', '  quit', ' quit'], rb=['aaa', ' domain default', '  authentication-scheme default', '  quit', ' quit', 'undo radius-server template NETOPS_RADIUS'])),
        ('h3c_comware', _ph(['display radius scheme all', 'display domain all'], exe=['radius scheme NETOPS_RADIUS', ' primary authentication {{radius_server}} {% if radius_port_auth %}{{radius_port_auth}}{% else %}1812{% endif %}', ' primary accounting {{radius_server}} {% if radius_port_acct %}{{radius_port_acct}}{% else %}1813{% endif %}', ' key authentication cipher {{radius_key}}', ' quit', 'domain default', " authentication lan-access radius-scheme NETOPS_RADIUS{% if local_fallback == 'yes' %} local{% endif %}", " authorization lan-access radius-scheme NETOPS_RADIUS{% if local_fallback == 'yes' %} local{% endif %}", ' accounting lan-access radius-scheme NETOPS_RADIUS', ' quit'], post=['display radius scheme all', 'display domain default'], rb=['domain default', ' authentication lan-access local', ' quit', 'undo radius scheme NETOPS_RADIUS'])),
        ('arista_eos', _ph(['show aaa', 'show radius'], exe=['radius-server host {{radius_server}} key 0 {{radius_key}}', 'aaa group server radius NETOPS_GROUP', ' server {{radius_server}}', "aaa authentication login default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}", "aaa authorization exec default group NETOPS_GROUP{% if local_fallback == 'yes' %} local{% endif %}"], rb=['no aaa authentication login default', 'no radius-server host {{radius_server}}', 'aaa authentication login default local'])),
    ]),
    _sc('qos-policy', 'QoS Traffic Shaping Policy', 'QoS 流量整形策略', 'Configure QoS classification, shaping and queuing policy', '配置 QoS 流量分类、整形和队列策略', 'Operations', '📊', 'medium', [
        _var('policy_name', 'Policy Name', 'text', True, 'VOIP_QOS'),
        _var('interface', 'Apply to Interface', 'text', True, 'GigabitEthernet0/1'),
        _var('priority_dscp', 'Priority Traffic DSCP (e.g. EF)', 'text', False, 'ef'),
        _var('priority_bw_pct', 'Priority Bandwidth %', 'number', False, '30'),
        _var('default_bw_pct', 'Default Class Bandwidth %', 'number', False, '50'),
    ], [
        ('cisco_ios', _ph(['show policy-map', 'show policy-map interface {{interface}}'], exe=['class-map match-all PRIORITY_CLASS', '{% if priority_dscp %} match dscp {{priority_dscp}}{% else %} match dscp ef{% endif %}', 'policy-map {{policy_name}}', ' class PRIORITY_CLASS', '  priority percent {% if priority_bw_pct %}{{priority_bw_pct}}{% else %}30{% endif %}', ' class class-default', '  bandwidth percent {% if default_bw_pct %}{{default_bw_pct}}{% else %}50{% endif %}', '  fair-queue', 'interface {{interface}}', ' service-policy output {{policy_name}}'], post=['show policy-map {{policy_name}}', 'show policy-map interface {{interface}}'], rb=['interface {{interface}}', ' no service-policy output {{policy_name}}', 'no policy-map {{policy_name}}', 'no class-map match-all PRIORITY_CLASS'])),
        ('cisco_nxos', 'cisco_ios', {'exe': ['class-map type qos match-all PRIORITY_CLASS', '{% if priority_dscp %} match dscp {{priority_dscp}}{% else %} match dscp ef{% endif %}', 'policy-map type qos {{policy_name}}', ' class PRIORITY_CLASS', '  set qos-group 1', ' class class-default', '  set qos-group 0', 'interface {{interface}}', ' service-policy type qos input {{policy_name}}'], 'rb': ['interface {{interface}}', ' no service-policy type qos input {{policy_name}}', 'no policy-map type qos {{policy_name}}']}),
        ('huawei_vrp', _ph(['display qos policy user-defined', 'display qos policy interface {{interface}}'], exe=['traffic classifier PRIORITY_CLASS operator or', '{% if priority_dscp %} if-match dscp {{priority_dscp}}{% else %} if-match dscp ef{% endif %}', ' quit', 'traffic behavior PRIORITY_ACTION', ' car cir 1000 pir 2000 cbs 187500 pbs 375000 green pass yellow pass red discard', ' quit', 'traffic policy {{policy_name}}', ' classifier PRIORITY_CLASS behavior PRIORITY_ACTION', ' quit', 'interface {{interface}}', ' traffic-policy {{policy_name}} outbound', ' quit'], post=['display qos policy interface {{interface}}', 'display traffic-policy applied-record'], rb=['interface {{interface}}', ' undo traffic-policy outbound', ' quit', 'undo traffic policy {{policy_name}}'])),
        ('h3c_comware', 'huawei_vrp', {'exe': ['traffic classifier PRIORITY_CLASS operator and', '{% if priority_dscp %} if-match dscp {{priority_dscp}}{% else %} if-match dscp ef{% endif %}', ' quit', 'traffic behavior PRIORITY_ACTION', ' car cir 1000 pir 2000', ' quit', 'qos policy {{policy_name}}', ' classifier PRIORITY_CLASS behavior PRIORITY_ACTION', ' quit', 'interface {{interface}}', ' qos apply policy {{policy_name}} outbound', ' quit'], 'rb': ['interface {{interface}}', ' undo qos apply policy outbound', ' quit', 'undo qos policy {{policy_name}}']}),
    ]),
    _sc('banner-motd', 'Banner / MOTD Configuration', 'Banner / MOTD 横幅配置', 'Configure login warning banner (MOTD) for compliance', '配置登录警告横幅（MOTD），满足合规要求', 'Operations', '📢', 'low', [
        _var('banner_text', 'Banner Text', 'textarea', True, 'WARNING: Authorized access only. Unauthorized access is prohibited and subject to criminal prosecution.'),
        _var('contact_email', 'Contact Email (optional)', 'text', False, 'noc@company.com'),
    ], [
        ('cisco_ios', _ph(['show banner motd'], exe=['banner motd ^C\n{{banner_text}}\n{% if contact_email %}Contact: {{contact_email}}{% endif %}\n^C'], post=['show banner motd', 'show banner login'], rb=['no banner motd'])),
        ('cisco_nxos', 'cisco_ios', {'post': _SAME}),
        ('cisco_iosxr', _ph(['show banner'], exe=['banner motd ^C\n{{banner_text}}\n{% if contact_email %}Contact: {{contact_email}}{% endif %}\n^C', 'commit'], rb=['no banner motd', 'commit'])),
        ('huawei_vrp', _ph(['display header'], exe=['header login information "{{banner_text}}{% if contact_email %} | Contact: {{contact_email}}{% endif %}"', 'header shell information "{{banner_text}}{% if contact_email %} | Contact: {{contact_email}}{% endif %}"'], rb=['undo header login', 'undo header shell'])),
        ('h3c_comware', 'huawei_vrp'),
        ('arista_eos', _ph(['show banner login'], exe=['banner login\n{{banner_text}}\n{% if contact_email %}Contact: {{contact_email}}{% endif %}\nEOF', 'banner motd\n{{banner_text}}\n{% if contact_email %}Contact: {{contact_email}}{% endif %}\nEOF'], post=['show banner login', 'show banner motd'], rb=['no banner login', 'no banner motd'])),
        ('juniper_junos', _ph(['show system login message'], exe=['set system login message "{{banner_text}}{% if contact_email %} | Contact: {{contact_email}}{% endif %}"'], rb=['delete system login message'])),
    ]),
    _sc('ipsla-monitor', 'IP SLA Connectivity Monitor', 'IP SLA 连通性监控', 'Configure IP SLA probe and track object for link monitoring', '配置 IP SLA 探测和 Track 对象，实现链路连通性监控', 'Operations', '📡', 'low', [
        _var('sla_id', 'SLA ID / Track ID', 'number', True, '1'),
        _var('target_ip', 'Target IP to Probe', 'text', True, '8.8.8.8'),
        _var('interval_sec', 'Probe Interval (seconds)', 'number', False, '30'),
        _var('timeout_ms', 'Timeout (milliseconds)', 'number', False, '5000'),
    ], [
        ('cisco_ios', _ph(['show ip sla summary', 'show track brief'], exe=['ip sla {{sla_id}}', ' icmp-echo {{target_ip}}', ' frequency {% if interval_sec %}{{interval_sec}}{% else %}30{% endif %}', ' timeout {% if timeout_ms %}{{timeout_ms}}{% else %}5000{% endif %}', 'ip sla schedule {{sla_id}} life forever start-time now', 'track {{sla_id}} ip sla {{sla_id}} reachability'], post=['show ip sla statistics {{sla_id}}', 'show track {{sla_id}}'], rb=['no track {{sla_id}}', 'no ip sla {{sla_id}}'])),
        ('cisco_nxos', 'cisco_ios', {'exe': ['ip sla {{sla_id}}', ' icmp-echo {{target_ip}}', ' frequency {% if interval_sec %}{{interval_sec}}{% else %}30{% endif %}', 'ip sla schedule {{sla_id}} life forever start-time now', 'track {{sla_id}} ip sla {{sla_id}} reachability']}),
        ('huawei_vrp', _ph(['display nqa results all', 'display nqa session all'], exe=['nqa test-instance admin sla_{{sla_id}}', ' test-type icmp', ' destination-address ipv4 {{target_ip}}', ' frequency {% if interval_sec %}{{interval_sec}}{% else %}30{% endif %}', ' timeout {% if timeout_ms %}{{timeout_ms}}{% else %}5000{% endif %}', ' start now', ' quit'], post=['display nqa results admin sla_{{sla_id}}', 'display nqa history admin sla_{{sla_id}}'], rb=['undo nqa test-instance admin sla_{{sla_id}}'])),
    ]),
]
