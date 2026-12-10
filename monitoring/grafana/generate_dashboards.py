import argparse
import difflib
import json
import os
import re
from copy import deepcopy
from pathlib import Path

false = False
true = True
null = None

ROOT_DIR = Path(__file__).resolve().parents[2]
DASHBOARDS_DIR = ROOT_DIR / "monitoring" / "grafana" / "dashboards"
SCOPED_WAN_DASHBOARD_PATH = DASHBOARDS_DIR.parent / "scoped" / "nexora-wan-scoped-overview.json"
FRONTEND_DASHBOARD_NAVIGATION_PATH = (
    ROOT_DIR / "src" / "generated" / "grafana_dashboard_navigation.ts"
)
TELEMETRY_DASHBOARD_SOURCE_PATH = (
    ROOT_DIR / "monitoring" / "grafana" / "dashboard_sources" / "nexora-telemetry-realtime.json"
)
PRESENTATION_CONFIG_PATH = ROOT_DIR / "monitoring" / "grafana" / "dashboard_presentation_v2.json"
DS_UID = "victoriametrics"
DASHBOARD_VERSION = 33
WAN_DASHBOARD_VERSION = 37
WAN_CIRCUITS_DASHBOARD_VERSION = 35
NO_VALUE_TEXT = "暂无采集数据"

# Nexora NOC Dark V2 palette. These defaults also keep newly authored panels
# aligned with the checked-in V2 presentation source below.
INFO_COLOR = "#3B82F6"
PRIMARY_BLUE_COLOR = INFO_COLOR
CYAN_COLOR = "#22D3EE"
HEALTHY_COLOR = "#22C55E"
PURPLE_COLOR = "#A78BFA"
WARNING_COLOR = "#F59E0B"
HIGH_COLOR = "#F97316"
CRITICAL_COLOR = "#F43F5E"
NEUTRAL_COLOR = "#64748B"
SOFT_GRAY_COLOR = "#94A3B8"
CLIENT_COLOR = PURPLE_COLOR

# Direction and fault colors are fixed by the V2 semantic palette.
INBOUND_COLOR = CYAN_COLOR
OUTBOUND_COLOR = PRIMARY_BLUE_COLOR
ERROR_COLOR = WARNING_COLOR
DISCARD_COLOR = CRITICAL_COLOR
MULTICAST_COLOR = PURPLE_COLOR
BROADCAST_COLOR = WARNING_COLOR
PPS_COLOR = CYAN_COLOR
UNKNOWN_COLOR = NEUTRAL_COLOR

ALERT_SEVERITY_LABELS = (
    ("critical", "严重"),
    ("major", "主要"),
    ("warning", "警告"),
    ("minor", "次要"),
    ("high", "高"),
    ("medium", "中"),
    ("low", "低"),
    ("info", "提示"),
    ("unknown", "未知"),
)

ALERT_SEVERITY_COLORS = {
    "critical": CRITICAL_COLOR,
    "major": HIGH_COLOR,
    "warning": WARNING_COLOR,
    "minor": PURPLE_COLOR,
    "high": HIGH_COLOR,
    "medium": WARNING_COLOR,
    "low": NEUTRAL_COLOR,
    "info": INFO_COLOR,
    "unknown": NEUTRAL_COLOR,
}


def alert_severity_thresholds(severity):
    """Color an open-alert count by severity without coloring zero as bad."""
    color = ALERT_SEVERITY_COLORS.get(severity, NEUTRAL_COLOR)
    steps = [{"color": HEALTHY_COLOR, "value": None}]
    if color != HEALTHY_COLOR:
        steps.append({"color": color, "value": 1})
    return steps

NO_COMPLETED_DELIVERY_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "-1": {"text": "暂无已完成投递", "color": NEUTRAL_COLOR},
        },
    },
]

UTILIZATION_THRESHOLDS = [
    {"color": HEALTHY_COLOR, "value": None},
    {"color": WARNING_COLOR, "value": 60},
    {"color": HIGH_COLOR, "value": 75},
    {"color": CRITICAL_COLOR, "value": 90},
]

OFFLINE_COUNT_THRESHOLDS = [
    {"color": HEALTHY_COLOR, "value": None},
    {"color": WARNING_COLOR, "value": 1},
    {"color": CRITICAL_COLOR, "value": 5},
]
AP_OFFLINE_COUNT_THRESHOLDS = [
    {"color": HEALTHY_COLOR, "value": None},
    {"color": CRITICAL_COLOR, "value": 1},
]

AP_STATE_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "associated": {"text": "在线", "color": HEALTHY_COLOR},
            "run": {"text": "在线", "color": HEALTHY_COLOR},
            "online": {"text": "在线", "color": HEALTHY_COLOR},
            "active": {"text": "在线", "color": HEALTHY_COLOR},
            "deassociated": {"text": "离线", "color": CRITICAL_COLOR},
            "idle": {"text": "离线", "color": CRITICAL_COLOR},
            "down": {"text": "离线", "color": CRITICAL_COLOR},
            "disconnected": {"text": "离线", "color": CRITICAL_COLOR},
            "not_reported": {"text": "离线", "color": CRITICAL_COLOR},
            "unknown": {"text": "未知", "color": UNKNOWN_COLOR},
            "join": {"text": "接入中", "color": WARNING_COLOR},
            "joinConfirm": {"text": "接入中", "color": WARNING_COLOR},
            "joining": {"text": "接入中", "color": WARNING_COLOR},
            "joinack": {"text": "接入中", "color": WARNING_COLOR},
            "download": {"text": "接入中", "color": WARNING_COLOR},
            "config": {"text": "接入中", "color": WARNING_COLOR},
            "data check": {"text": "接入中", "color": WARNING_COLOR},
            "image load": {"text": "接入中", "color": WARNING_COLOR},
            "downloading image": {"text": "接入中", "color": WARNING_COLOR},
        },
    },
]

STATUS_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "1": {"text": "Up", "color": HEALTHY_COLOR},
            "2": {"text": "down", "color": CRITICAL_COLOR},
            "0": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
            "3": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
            "4": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
            "5": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
            "6": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
            "7": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
        },
    },
    {
        "type": "special",
        "options": {
            "match": "null",
            "result": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
        },
    },
    {
        "type": "special",
        "options": {
            "match": "nan",
            "result": {"text": "UNKNOWN", "color": NEUTRAL_COLOR},
        },
    },
]

ADMIN_STATUS_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "1": {"text": "启用"},
            "2": {"text": "停用"},
            "3": {"text": "测试中"},
            "0": {"text": "未知"},
            "4": {"text": "未知"},
            "5": {"text": "未知"},
            "6": {"text": "未知"},
            "7": {"text": "未知"},
        },
    },
    {
        "type": "special",
        "options": {
            "match": "null",
            "result": {"text": "未知"},
        },
    },
    {
        "type": "special",
        "options": {
            "match": "nan",
            "result": {"text": "未知"},
        },
    },
]

RECENT_CHANGE_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "0": {"text": "当前无近期变化", "color": HEALTHY_COLOR},
        },
    },
]

INTERFACE_ROLE_LABEL = "接口用途"
INTERFACE_ROLE_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            "unclassified": {"text": "用途待确认", "color": NEUTRAL_COLOR},
        },
    },
]
DEVICE_ROLE_VALUE_LABELS = {
    role: label
    for label, roles in (
        ("核心层", ("core", "Core", "core_switch", "core switch", "Core Switch", "核心", "核心层", "核心交换机")),
        ("汇聚层", (
            "distribution", "Distribution", "dist", "Dist", "aggregation", "Aggregation", "aggregation_switch",
            "aggregation switch", "distribution_switch", "distribution switch",
            "Aggregation Switch", "Distribution Switch", "汇聚", "汇聚层", "汇聚交换机",
        )),
        ("接入层", ("access", "Access", "access_switch", "access switch", "Access Switch", "接入", "接入层", "接入交换机")),
        ("边缘设备", ("edge", "edge_device", "edge device", "Edge Device", "边缘", "边缘设备")),
        ("交换机", ("switch", "Switch", "交换机")),
        ("路由器", ("router", "Router", "路由器")),
        ("网关", ("gateway", "Gateway", "网关")),
        ("防火墙", ("firewall", "Firewall", "防火墙")),
        ("无线控制器", (
            "wireless_controller", "wireless controller", "wireless_ac",
            "Wireless Controller", "wireless ac", "Wireless AC", "wlc", "WLC",
            "无线控制器", "无线AC", "无线接入控制器",
        )),
        ("无线接入点", (
            "wireless_ap", "wireless ap", "Wireless AP", "access point",
            "Access Point", "ap", "AP", "无线AP", "无线接入点",
        )),
        ("负载均衡", (
            "load_balancer", "load-balancer", "load balancer", "Load Balancer", "负载均衡",
        )),
        ("WAF", ("waf", "WAF", "Web应用防火墙")),
        ("VPN 网关", ("vpn", "vpn_gateway", "VPN Gateway", "VPN 网关", "VPN网关")),
        ("SD-WAN 边缘", (
            "sdwan_edge", "sd_wan_edge", "sd-wan_edge", "sdwan edge", "SD-WAN Edge", "SD-WAN 边缘", "SD-WAN边缘",
        )),
        ("带外管理交换机", ("oob_switch", "oob switch", "OOB Switch", "带外管理交换机", "OOB管理交换机")),
        ("服务器交换机", ("server_switch", "server switch", "Server Switch", "服务器交换机")),
        ("服务器", ("server", "Server", "host", "服务器", "主机")),
        ("应用服务器", ("application_server", "Application Server", "app", "应用服务器")),
        ("数据库服务器", ("database_server", "Database Server", "database", "db", "数据库服务器")),
        ("Web 服务器", ("web_server", "Web Server", "web", "Web服务器")),
        ("文件服务器", ("file_server", "File Server", "file", "文件服务器")),
        ("中间件服务器", ("middleware_server", "Middleware Server", "中间件服务器")),
        ("备份服务器", ("backup_server", "Backup Server", "backup", "备份服务器")),
        ("虚拟机", ("vm", "virtual-machine", "virtual machine", "虚拟机")),
        ("虚拟化宿主机", ("hypervisor", "虚拟化宿主机")),
        ("存储设备", ("storage", "存储设备")),
        ("配线架", ("patch_panel", "配线架")),
        ("PDU", ("pdu", "PDU", "电源分配单元")),
        ("UPS", ("ups", "UPS", "不间断电源")),
        ("其他网络设备", ("other_network", "其他网络设备")),
        ("其他", ("other", "Other", "其他")),
        ("未分配", ("unassigned", "未分配")),
        ("未分类", ("unclassified", "未分类")),
        ("未知", ("unknown", "Unknown", "未知")),
    )
    for role in roles
}
DEVICE_ROLE_VALUE_MAPPINGS = [
    {
        "type": "value",
        "options": {
            role: {"text": label}
            for role, label in DEVICE_ROLE_VALUE_LABELS.items()
        },
    },
]


def localized_role_variable_query(targets):
    """Return role options with Chinese display text and raw query values."""
    expression = f"count by (role) ({targets})"
    expression = f'label_replace({expression}, "role_label", "其他角色：$1", "role", "(.+)")'
    roles_by_label = {}
    for role, label in DEVICE_ROLE_VALUE_LABELS.items():
        roles_by_label.setdefault(label, []).append(role)

    regex_meta = set(r"\\.^$|?*+()[]{}")
    for label, roles in sorted(roles_by_label.items()):
        alternates = "|".join(
            "".join(f"\\{char}" if char in regex_meta else char for char in role)
            for role in sorted(roles, key=str.casefold)
        )
        role_regex = f"^({alternates})$".replace("\\", "\\\\")
        expression = (
            f'label_replace({expression}, "role_label", "{label}", "role", "{role_regex}")'
        )

    return (
        f"query_result({expression})",
        '/.*role="(?<value>[^\"]+)",role_label="(?<text>[^\"]+)".*/',
    )
INTERFACE_PROFILE_LABELS = "interface_role, utilization_warn_pct, utilization_high_pct, utilization_critical_pct"

DEV_JOIN = ""
INTERFACE_JOIN_LABELS = "tenant_id, asset_id, instance, ifIndex"
IF_JOIN = (
    f"* on({INTERFACE_JOIN_LABELS}) "
    f"group_left(ifName, {INTERFACE_PROFILE_LABELS}) "
    f"((ifName * 0 + 1) or on({INTERFACE_JOIN_LABELS}) (ifOperStatus * 0 + 1))"
)
NETWORK_JOB = 'job="network_snmp"'
HARDWARE_INVENTORY_JOB = 'job="platform_hardware_inventory"'
WIRELESS_DEVICE_LABELS = "site_name,vendor,role,hostname"


def wireless_clients_by_device(inventory_selector):
    """Return only LibreNMS-rule-backed controller/SSID/radio counts by device.

    Missing normalized inventory remains No data. Raw vendor OIDs from the
    separate snmp_exporter path are not a fallback source.
    """
    controller_clients = (
        f"sum by ({WIRELESS_DEVICE_LABELS}) ("
        f"nexora_wireless_sensor_value{{{inventory_selector},"
        'component_class="wireless_controller",sensor_class="clients"})'
    )
    ssid_clients = (
        f"sum by ({WIRELESS_DEVICE_LABELS}) ("
        f"nexora_wireless_sensor_value{{{inventory_selector},"
        'component_class="wireless_ssid",sensor_class="clients"})'
    )
    radio_clients = (
        f"sum by ({WIRELESS_DEVICE_LABELS}) ("
        f"nexora_wireless_sensor_value{{{inventory_selector},"
        'component_class="wireless_radio",sensor_class="clients"})'
    )
    inventory_clients = (
        f"({controller_clients} or on({WIRELESS_DEVICE_LABELS}) "
        f"({ssid_clients} or on({WIRELESS_DEVICE_LABELS}) {radio_clients}))"
    )
    expression = inventory_clients
    # Keep the query contract executable and reviewable: this guard catches a
    # future edit that accidentally drops the SSID fallback or fabricates 0.
    assert f"sum by ({WIRELESS_DEVICE_LABELS})" in expression
    assert 'component_class="wireless_controller",sensor_class="clients"' in expression
    assert 'component_class="wireless_ssid",sensor_class="clients"' in expression
    assert 'component_class="wireless_radio",sensor_class="clients"' in expression
    assert 'source_type=~"librenms_rule|librenms_mib_rule"' in expression
    assert "vector(0)" not in expression
    assert "hwWlan" not in expression and "hh3cDot11" not in expression
    return expression


def wireless_ssid_clients_by_device(inventory_selector):
    """Prefer controller SSID counts, then sum named BSS rows per SSID.

    Huawei exposes controller SSID rows; H3C exposes SSID names on BSS
    rows. Keep their scopes separate so overlapping sources are not added
    together, and ignore BSS rows without an SSID name.
    """
    labels = f"{WIRELESS_DEVICE_LABELS},ssid"
    ssid_clients = (
        f"sum by ({labels}) (nexora_wireless_sensor_value{{{inventory_selector},"
        'component_class="wireless_ssid",sensor_class="clients",ssid!=""})'
    )
    bss_clients = (
        f"sum by ({labels}) (nexora_wireless_sensor_value{{{inventory_selector},"
        'component_class="wireless_bss",sensor_class="clients",ssid!=""})'
    )
    return f"({ssid_clients} or on({labels}) {bss_clients})"


def counter_rate_expr(high_capacity_metric, legacy_metric, selector):
    """Return a Counter64-first rate with a Counter32 fallback.

    IF-MIB exposes both counter widths.  ``or`` is intentionally applied after
    ``rate`` so a device that does not expose the high-capacity object still
    contributes traffic instead of disappearing from the dashboard. Match on
    the stable target/interface identity so HC takes precedence even when its
    optional display or profile labels differ from the legacy series. The
    selected branch keeps its original labels for downstream presentation.
    """
    high = f"rate({high_capacity_metric}{{{selector}}}[5m])"
    legacy = f"rate({legacy_metric}{{{selector}}}[5m])"
    return f"({high} or on({INTERFACE_JOIN_LABELS}) {legacy})"


def interface_speed_bps_expr(selector):
    """Use ifHighSpeed where available; reject saturated 32-bit ifSpeed."""
    high_capacity = f'((ifHighSpeed{{{selector}}} > 0) * 1000000)'
    legacy = (
        f'((ifSpeed{{{selector}}} > 0) and '
        f'(ifSpeed{{{selector}}} < 4294967295))'
    )
    return f"({high_capacity} or on({INTERFACE_JOIN_LABELS}) {legacy})"


INTERFACE_UTILIZATION_CAPACITY_DESCRIPTION = (
    "VLAN 三层接口的利用率表示它占共享承载聚合口有效容量的比例。"
    "分母取 SNMP 确认同时收发的成员速率之和。"
    "24h 峰值、P95 和覆盖率使用相同的五分钟采样网格（与 5 分钟速率窗口一致）。覆盖率是有效利用率点占该窗口全部采样点的比例。"
)
INTERFACE_CAPACITY_TABLE_DESCRIPTION = (
    "分母行显示用于计算利用率的带宽。成员行逐口显示 SNMP 采到的速率和转发状态，"
    "只有确认双向转发的成员才计入分母。"
)
INTERFACE_CAPACITY_COLUMN_ORDER = {
    "site_name": 0, "hostname": 1, "ifName": 2, "capacity_row": 3, "carrier_ifName": 4,
    "member_ifName": 5, "Value": 6, "member_state": 7, "capacity_status": 8,
    "ifAlias": 9, "instance": 10, "vendor": 11, "role": 12,
    "interface_role": 13, "utilization_warn_pct": 14, "utilization_high_pct": 15, "utilization_critical_pct": 16,
}
INTERFACE_CAPACITY_COLUMN_NAMES = {
    "capacity_row": "项目", "carrier_ifName": "承载聚合口",
    "member_ifName": "成员口", "member_state": "成员状态", "capacity_status": "缺失原因",
}


def interface_utilization_capacity_bps_expr(selector):
    """Use measured carrier capacity for VLAN interfaces across vendors."""
    vlan_names = r"(?i)(vlan(if|[-_ ]?interface)?|svi|bvi|bdi|irb|ve)[-_. ]*[0-9]+([.][0-9]+)?"
    name_series = f"ifName{{{selector}}}"
    # Only keep names matching the pattern. Apply IF-MIB type evidence as well
    # so a VLAN interface with an unfamiliar name cannot use its own rate.
    vlan_interfaces = (
        f'ifName{{{selector},ifName=~"{vlan_names}"}}'
        f' or on({INTERFACE_JOIN_LABELS}) (ifType{{{selector}}} == 135 or ifType{{{selector}}} == 136)'
    )
    identity = "tenant_id, asset_id, ifIndex, ifName"
    named_interfaces = f"max by ({identity}, instance, hostname, site_name, vendor, role) ({name_series} * 0 + 1)"
    unique_interfaces = f"(({named_interfaces}) and on({identity}) (count by ({identity}) ({named_interfaces}) == 1))"
    carrier = f"max by ({identity}, carrier_ifName) (nexora_svi_carrier_capacity_bps > 0)"
    unique_carrier = f"(({carrier}) and on({identity}) (count by ({identity}) ({carrier}) == 1))"
    return (
        f"(({unique_interfaces} * on({identity}) group_left(carrier_ifName) {unique_carrier})"
        f" or on({INTERFACE_JOIN_LABELS}) ({interface_speed_bps_expr(selector)}"
        f" unless on({INTERFACE_JOIN_LABELS}) ({vlan_interfaces})))"
    )


def interface_utilization_expr(rate, capacity):
    denominator = f"max by ({INTERFACE_JOIN_LABELS}) ({capacity})"
    return f"(({rate} * 8) / on({INTERFACE_JOIN_LABELS}) group_left {denominator} * 100)"


INTERFACE_UTILIZATION_HISTORY_STEP = "5m"


def interface_utilization_history_expr(in_rate, out_rate, speed):
    """Join-free per-interface utilization used inside 24h subqueries.

    Review #50: the 24h peak/P95/coverage rows used to evaluate the full
    ``current`` expression (profile join, admin/oper state joins and SVI
    carrier capacity) 1440 times per query. The history expression keeps only
    rate / capacity keyed by the interface identity; the display labels and
    the admin/oper filter are applied once, outside the subquery.
    """
    in_util = interface_utilization_expr(in_rate, speed)
    out_util = interface_utilization_expr(out_rate, speed)
    return (
        f"max by ({INTERFACE_JOIN_LABELS}) ("
        f'label_replace({in_util}, "direction", "in", "", "") or '
        f'label_replace({out_util}, "direction", "out", "", ""))'
    )


def interface_capacity_table_queries(selector, join, labels, speed, current, history=None):
    """Keep unavailable rows in tables, outside utilization stats and rankings."""
    interface = INTERFACE_JOIN_LABELS
    reason_identity = "tenant_id, asset_id, ifIndex, ifName"
    inventory = f"max by ({labels}) ((ifOperStatus{{{selector}}} * 0 + 1) {join})"
    capacity = f"max by ({labels}, carrier_ifName) ({speed} {join})"
    unavailable = f"(({inventory}) unless on({interface}) ({capacity}))"
    reasons = f"max by ({reason_identity}, capacity_status) (nexora_svi_carrier_capacity_unavailable == 1)"
    unique_reasons = f"(({reasons}) and on({reason_identity}) (count by ({reason_identity}) ({reasons}) == 1))"
    classified = f"({unavailable} * on({reason_identity}) group_left(capacity_status) {unique_reasons})"
    unclassified = f'label_replace({unavailable}, "capacity_status", "未取得有效容量样本", "", "")'
    # -1 is only a rendering value. Grafana maps it to "无数据".
    missing_capacity = f"(({classified} or on({interface}) {unclassified}) * -1)"
    display_capacity = (
        f'label_replace(({capacity} or on({interface}) {missing_capacity}), "capacity_row", "利用率分母", "", "")'
    )
    member_labels = f"{reason_identity}, carrier_ifName, member_ifName, member_state"
    member_speeds = f"max by ({member_labels}) (nexora_svi_carrier_member_speed_bps > 0)"
    missing_member_speeds = f"max by ({member_labels}) (nexora_svi_carrier_member_speed_unknown == 1)"
    members = (
        f"({member_speeds} or on({reason_identity}, carrier_ifName, member_ifName) ({missing_member_speeds} * -2))"
    )
    unique_inventory = f"(({inventory}) and on({reason_identity}) (count by ({reason_identity}) ({inventory}) == 1))"
    inventory_labels = ", ".join(label for label in labels.split(", ") if label not in reason_identity.split(", "))
    member_rows = (
        f'label_replace(({unique_inventory} * on({reason_identity}) group_right({inventory_labels}) {members}), '
        '"capacity_row", "聚合成员", "", "")'
    )
    no_traffic = (
        f"((({inventory}) and on({interface}) ({capacity})) unless on({interface}) ({current}))"
    )
    missing_traffic = f'(label_replace({no_traffic}, "capacity_status", "缺少流量样本", "", "") * -1)'
    display_current = (
        f"(({current}) or on({interface}) {missing_capacity} or on({interface}) {missing_traffic})"
    )
    if history is None:
        step = "1m"
        samples = f"({current})[24h:{step}]"

        def labelled(expr):
            return expr
    else:
        step = INTERFACE_UTILIZATION_HISTORY_STEP
        samples = f"({history})[24h:{step}]"

        def labelled(expr):
            # Borrow display labels and the admin/oper filter from the
            # inventory rows; values come from the join-free history.
            return f"((({inventory}) * 0) + on({interface}) group_left() ({expr}))"
    coverage = (
        f"({labelled(f'100 * count_over_time({samples}) / scalar(count_over_time((vector(1))[24h:{step}]))')}"
        f" or on({interface}) (({inventory}) * 0))"
    )
    stats = (
        (display_current, "当前利用率"),
        (labelled(f"max_over_time({samples})"), "24h峰值利用率"),
        (labelled(f"quantile_over_time(0.95, {samples})"), "24h P95利用率"),
        (coverage, "24h 有效样本覆盖率"),
    )
    rows = " or ".join(
        f'label_replace(({expr}), "capacity_stat", "{name}", "", "")' for expr, name in stats
    )
    return f"({display_capacity} or {member_rows})", rows


def filtered_interface_join(selector, *, alias_selector=None, fallback_status=True):
    """Attach the interface name and configured description after filtering.

    ``ifAlias`` is the IF-MIB object populated by a device's interface
    ``description`` command. It is exported as a separate metric with
    ``ifIndex`` and ``ifAlias`` labels, so its selector must not require the
    ``ifName`` lookup label. ``ifIndex`` remains an internal join key; it is
    never exposed as a table column or variable. The name fallback keeps
    rows visible when an interface has no alias series; the optional status
    fallback also handles devices that do not expose an ifName series.
    """
    # The same SNMP endpoint can be assigned to multiple CMDB assets or
    # tenants. Keep those dimensions through each side of the join so distinct
    # interface names/descriptions do not become duplicate (instance, ifIndex)
    # matches. Collector/context identity is not exported as a sample label;
    # this key therefore scopes the join to the strongest identity available
    # in the current target contract.
    identity = INTERFACE_JOIN_LABELS
    profile_group = f"ifName, {INTERFACE_PROFILE_LABELS}"
    name_expr = f"max by ({identity}, {profile_group}) (ifName{{{selector}}} * 0 + 1)"
    alias_selector = alias_selector or selector
    alias_source = f"max by ({identity}, ifAlias) (ifAlias{{{alias_selector}}} * 0 + 1)"
    metadata_expr = (
        f"(({name_expr}) * on({identity}) group_left(ifAlias) "
        f"({alias_source})) or on({identity}) ({name_expr})"
    )
    if fallback_status:
        status_fallback = f"max by ({identity}) (ifOperStatus{{{selector}}} * 0 + 1)"
        metadata_expr = f"({metadata_expr}) or on({identity}) {status_fallback}"
    return (
        f"* on({identity}) group_left(ifName, ifAlias, {INTERFACE_PROFILE_LABELS}) "
        f"({metadata_expr})"
    )


def interface_rate_sum(metrics, selector, interface_join):
    """Sum collected counter rates while preserving no-data when all are absent.

    Rate is evaluated before aggregation. A metric-name selector lets a device
    contribute whichever members of an optional counter family it exports,
    without fabricating zero samples when every member is missing.
    """
    labels = "tenant_id, asset_id, instance, hostname, site_name, ifIndex, ifName, ifAlias, interface_role, utilization_warn_pct, utilization_high_pct, utilization_critical_pct"
    metric_pattern = "|".join(str(metric) for metric in metrics)
    family_rate = f'rate({{__name__=~"^({metric_pattern})$",{selector}}}[5m]) {interface_join}'
    return f"sum by ({labels}) ({family_rate})"


def interface_empty_fallback(status_expr, positive_rows_expr):
    """Return one labelled fallback row when status exists but no rows do.

    The two global counts make this a singleton row for the whole selection.
    If the status metric is absent, the availability gate is empty and Grafana
    correctly keeps the panel in No data state.
    """
    status_available = f"((count({status_expr}) or vector(0)) > 0)"
    rows_absent = f"((count({positive_rows_expr}) or vector(0)) == 0)"
    empty_selection = f"({status_available} and on() {rows_absent}) * 0"
    return f'label_replace({empty_selection}, "ifName", "近24h无近期变化", "", "")'

def stat_panel(
    pid,
    title,
    expr,
    x,
    y,
    w=4,
    h=4,
    unit="",
    color=INFO_COLOR,
    thresholds=None,
    description=None,
    graph_mode="none",
    value_mappings=None,
    no_value=None,
    text_mode="auto",
):
    steps = [{"color": color, "value": None}]
    if thresholds:
        steps = thresholds
    no_value_text = NO_VALUE_TEXT if no_value is None else no_value
    mappings = deepcopy(value_mappings or [])
    mapped_specials = {
        (item.get("options") or {}).get("match")
        for item in mappings
        if item.get("type") == "special"
    }
    for match in ("null", "nan"):
        if match not in mapped_specials:
            mappings.append({
                "type": "special",
                "options": {
                    "match": match,
                    "result": {"text": no_value_text, "color": NEUTRAL_COLOR},
                },
            })

    panel = {
        "id": pid,
        "title": title,
        "type": "stat",
        "datasource": {"type": "prometheus", "uid": DS_UID},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "noValue": no_value_text,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps}
            },
            "overrides": []
        },
        "options": {
            "colorMode": "background",
            "graphMode": graph_mode,
            "justifyMode": "center",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": text_mode,
            "text": {"titleSize": 13, "valueSize": 28},
        },
        # Stat cards represent current state or a rolling aggregate's current
        # sample; a range query plus lastNotNull can retain a stale value after
        # the source series disappears.
        "targets": [{"expr": expr, "refId": "A", "instant": True}]
    }
    if mappings:
        panel["fieldConfig"]["defaults"]["mappings"] = mappings
    if description:
        panel["description"] = description
    return panel


def gauge_panel(pid, title, expr, x, y, w=6, h=5, unit="percent", thresholds=None, description=None):
    """Render one selected device's current hardware utilization as a Gauge."""
    steps = thresholds or [
        {"color": HEALTHY_COLOR, "value": None},
        {"color": WARNING_COLOR, "value": 70},
        {"color": CRITICAL_COLOR, "value": 85},
    ]
    panel = {
        "id": pid,
        "title": title,
        "type": "gauge",
        "datasource": {"type": "prometheus", "uid": DS_UID},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "min": 0,
                "max": 100,
                "noValue": NO_VALUE_TEXT,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": False,
            "showThresholdMarkers": True,
            "sizing": "auto",
            "minVizWidth": 75,
            "minVizHeight": 75,
        },
        "targets": [{"expr": expr, "instant": True, "refId": "A"}],
    }
    if description:
        panel["description"] = description
    return panel

def timeseries_color_override(matcher_id, matcher_options, color):
    return {
        "matcher": {"id": matcher_id, "options": matcher_options},
        "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}],
    }


def timeseries_panel(
    pid,
    title,
    targets,
    x,
    y,
    w=12,
    h=8,
    unit="",
    color_overrides=None,
    legend_display_mode="table",
    legend_placement="bottom",
    legend_calcs=None,
    description=None,
    line_interpolation="smooth",
):
    panel = {
        "id": pid,
        "title": title,
        "type": "timeseries",
        "datasource": {"type": "prometheus", "uid": DS_UID},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "noValue": NO_VALUE_TEXT,
                "color": {"mode": "palette-classic"},
                "custom": {
                    "drawStyle": "line",
                    "lineInterpolation": line_interpolation,
                    "lineWidth": 2,
                    "fillOpacity": 18,
                    "gradientMode": "opacity",
                    "showPoints": "never",
                }
            },
            "overrides": color_overrides or []
        },
        "options": {
            "legend": {
                "displayMode": legend_display_mode,
                "placement": legend_placement,
                "showLegend": True,
                "calcs": legend_calcs if legend_calcs is not None else ["lastNotNull", "max", "mean"],
            },
            "tooltip": {"mode": "multi", "sort": "desc"}
        },
        "targets": targets
    }
    if description:
        panel["description"] = description
    return panel

def clean_organize_transformation(
    value_col_name="数值",
    extra_renames=None,
    extra_indices=None,
    *,
    interface_description_label="ifDescr",
    keep_asset_id=False,
    extra_excludes=None,
    show_snmp_module=False,
):
    description_index = interface_description_label
    renames = {
        "sysName": "设备名称",
        "hostname": "设备名称",
        "instance": "采集目标",
        "site_name": "站点",
        "ifName": "接口全称",
        interface_description_label: "接口描述",
        "vendor": "厂商",
        "role": "角色",
        "interface_role": INTERFACE_ROLE_LABEL,
        "utilization_warn_pct": "预警阈值 (%)",
        "utilization_high_pct": "高位阈值 (%)",
        "utilization_critical_pct": "严重阈值 (%)",
        "Value": value_col_name,
    }
    if extra_renames:
        renames.update(extra_renames)
    index_by_name = {
        "site_name": 0,
        "hostname": 1,
        "instance": 2,
        "ifName": 3,
        description_index: 4,
        "vendor": 5,
        "role": 6,
        "interface_role": 7,
        "utilization_warn_pct": 8,
        "utilization_high_pct": 9,
        "utilization_critical_pct": 10,
        "Value": 11,
    }
    if show_snmp_module:
        # #49: one device has one scrape target per SNMP module.
        renames["snmp_module"] = "采集模块"
        index_by_name["snmp_module"] = 3
    if extra_indices:
        index_by_name.update(extra_indices)
    excludes = {
        "Time": True,
        "__name__": True,
        "ifIndex": True,
        "asset_id": not keep_asset_id,
        "nexora_asset_id": True,
        "nexora_hostname": True,
        "nexora_module": True,
        "nexora_platform": True,
        "nexora_role": True,
        "nexora_site_id": True,
        "nexora_site_name": True,
        "nexora_tenant_id": True,
        "nexora_vendor": True,
        "job": True,
        "tenant_id": True,
        "site_id": True,
        "platform": True,
        "sysName": True,
        "nexora_interface_role": True,
    }
    if show_snmp_module:
        excludes["snmp_module"] = False
    if extra_excludes:
        excludes.update(extra_excludes)
    result = [
        {
            "id": "organize",
            "options": {
                "excludeByName": excludes,
                "indexByName": index_by_name,
                "renameByName": renames,
            }
        }
    ]

    if interface_description_label != "ifDescr":
        result[0]["options"]["excludeByName"]["ifDescr"] = True
    return result

def table_panel(
    pid,
    title,
    expr,
    x,
    y,
    w=12,
    h=8,
    unit="",
    transformations=None,
    value_col_name="数值",
    value_mappings=None,
    gauge=False,
    thresholds=None,
    targets=None,
    detail_link=False,
    device_detail_link=False,
    color_mapped_cells=False,
    mapped_cell_mode="color-text",
    extra_value_mappings=None,
    description=None,
    map_interface_role=None,
    extra_color_mapped_cells=None,
):
    overrides = []
    value_properties = []
    if unit:
        value_properties.append({"id": "unit", "value": unit})
    if gauge:
        value_properties.extend([
            {"id": "min", "value": 0},
            {"id": "max", "value": 100},
            {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "gradient"}},
        ])
    if thresholds:
        value_properties.append({
            "id": "thresholds",
            "value": {"mode": "absolute", "steps": thresholds},
        })
    if value_mappings:
        value_properties.append({"id": "mappings", "value": value_mappings})
    if value_properties:
        overrides.append({
            "matcher": {"id": "byName", "options": value_col_name},
            "properties": value_properties,
        })
    if color_mapped_cells:
        overrides.append({
            "matcher": {"id": "byName", "options": value_col_name},
            "properties": [{
                "id": "custom.cellOptions",
                "value": {"type": mapped_cell_mode},
            }],
        })
    for field_name, mappings in (extra_value_mappings or {}).items():
        overrides.append({
            "matcher": {"id": "byName", "options": field_name},
            "properties": [{"id": "mappings", "value": mappings}],
        })
    for field_name, cell_mode in (extra_color_mapped_cells or {}).items():
        matcher = {"id": "byName", "options": field_name}
        existing_override = next(
            (override for override in overrides if override["matcher"] == matcher),
            None,
        )
        property_value = {
            "id": "custom.cellOptions",
            "value": {"type": cell_mode},
        }
        if existing_override:
            existing_override["properties"].append(property_value)
        else:
            overrides.append({"matcher": matcher, "properties": [property_value]})
    if detail_link:
        overrides.append({
            "matcher": {"id": "byName", "options": "接口全称"},
            "properties": [{
                "id": "links",
                "value": [{
                    "title": "打开接口详情",
                    "url": "/d/nexora-interface-detail/interface-detail?var-site=${__data.fields[\"站点\"]}&var-vendor=${__data.fields[\"厂商\"]}&var-role=${__data.fields[\"角色\"]}&var-device=${__data.fields[\"设备名称\"]}&var-interface_role=${__data.fields[\"接口用途\"]}&var-interface=${__data.fields[\"接口全称\"]}&from=${__from}&to=${__to}",
                    "targetBlank": False,
                }],
            }],
        })
    if device_detail_link:
        overrides.append({
            "matcher": {"id": "byName", "options": "asset_id"},
            "properties": [{"id": "custom.hidden", "value": True}],
        })
        overrides.append({
            "matcher": {"id": "byName", "options": "设备名称"},
            "properties": [{
                "id": "links",
                "value": [{
                    "title": "打开设备详情",
                    "url": "/d/nexora-network-device/device-detail?var-asset_id=${__data.fields[\"asset_id\"]}&from=${__from}&to=${__to}",
                    "targetBlank": False,
                }],
            }],
        })
    query_sources = [expr] + [target.get("expr", "") for target in (targets or [])]
    if map_interface_role is None:
        map_interface_role = "interface_role" in " ".join(query_sources)
    if map_interface_role:
        overrides.append({
            "matcher": {"id": "byName", "options": INTERFACE_ROLE_LABEL},
            "properties": [{"id": "mappings", "value": INTERFACE_ROLE_VALUE_MAPPINGS}],
        })
    panel = {
        "id": pid,
        "title": title,
        "type": "table",
        "datasource": {"type": "prometheus", "uid": DS_UID},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {
            "defaults": {
                "unit": "none",
                "noValue": NO_VALUE_TEXT,
                "color": {"mode": "thresholds"},
                "custom": {"filterable": True},
            },
            "overrides": overrides
        },
        "options": {
            "cellHeight": "sm",
            "showHeader": True,
            "footer": {"show": False},
            "enablePagination": True,
        },
        "targets": targets or [{"expr": expr, "format": "table", "instant": True, "refId": "A"}]
    }
    if transformations:
        panel["transformations"] = transformations
    if description:
        panel["description"] = description
    return panel


def row_panel(pid, title, y):
    return {
        "id": pid,
        "title": title,
        "type": "row",
        "collapsed": False,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
        "panels": [],
    }


def insert_section_rows(panels, sections):
    """Insert visible Grafana row headings at existing grid boundaries."""
    rows = []
    existing_ids = {panel.get("id") for panel in panels}
    next_row_id = 900
    for title, before_y in sorted(sections, key=lambda item: item[1]):
        shift = sum(1 for _, prior_y in sections if prior_y < before_y)
        row_y = before_y + shift
        while next_row_id in existing_ids:
            next_row_id += 1
        rows.append(row_panel(next_row_id, title, row_y))
        existing_ids.add(next_row_id)
        next_row_id += 1
        for panel in panels:
            grid = panel.get("gridPos") or {}
            if int(grid.get("y", -1)) >= before_y:
                grid["y"] = int(grid["y"]) + 1
    return sorted([*panels, *rows], key=lambda panel: (panel.get("gridPos", {}).get("y", 0), panel.get("gridPos", {}).get("x", 0)))


def normalize_summary_cards(panels, target_height=4):
    """Give the first row of Stat/Gauge summaries enough vertical room for clear values."""
    summary_panels = [panel for panel in panels if panel.get("type") in {"stat", "gauge"}]
    if not summary_panels:
        return panels

    summary_y = min(int((panel.get("gridPos") or {}).get("y", 0)) for panel in summary_panels)
    summary_row = [
        panel for panel in summary_panels
        if int((panel.get("gridPos") or {}).get("y", 0)) == summary_y
    ]
    old_bottom = max(
        int((panel.get("gridPos") or {}).get("y", 0))
        + int((panel.get("gridPos") or {}).get("h", 0))
        for panel in summary_row
    )
    target_bottom = summary_y + max(
        target_height,
        max(int((panel.get("gridPos") or {}).get("h", 0)) for panel in summary_row),
    )
    shift = target_bottom - old_bottom

    for panel in summary_row:
        grid = panel.setdefault("gridPos", {})
        grid["h"] = max(target_height, int(grid.get("h", 0)))
    if shift > 0:
        summary_ids = {panel.get("id") for panel in summary_row}
        for panel in panels:
            if panel.get("id") in summary_ids:
                continue
            grid = panel.get("gridPos") or {}
            if int(grid.get("y", -1)) >= old_bottom:
                grid["y"] = int(grid["y"]) + shift
    return panels

def multi_value_stat(panel, series):
    """One stat card that shows several related values side by side, instead of one card each."""
    panel["targets"] = [
        {"expr": expr, "legendFormat": name, "refId": chr(65 + index), "instant": True}
        for index, (name, expr) in enumerate(series)
    ]
    panel.setdefault("options", {})["textMode"] = "value_and_name"
    return panel

def bar_gauge_panel(
    pid,
    title,
    expr,
    x,
    y,
    w=12,
    h=8,
    unit="percent",
    *,
    legend_format="{{sysName}} {{instance}}",
    thresholds=None,
    max_value=100,
    color=None,
    color_overrides=None,
    instant=False,
    description=None,
):
    defaults = {"unit": unit, "min": 0, "noValue": NO_VALUE_TEXT}
    if max_value is not None:
        defaults["max"] = max_value
    if color:
        defaults["color"] = {"mode": "fixed", "fixedColor": color}
    else:
        defaults["color"] = {"mode": "thresholds"}
    threshold_steps = thresholds if thresholds is not None else UTILIZATION_THRESHOLDS
    if threshold_steps:
        defaults["thresholds"] = {"mode": "absolute", "steps": threshold_steps}
    panel = {
        "id": pid,
        "title": title,
        "type": "bargauge",
        "datasource": {"type": "prometheus", "uid": DS_UID},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {
            "defaults": defaults,
            "overrides": color_overrides or []
        },
        "options": {
            "displayMode": "gradient",
            "orientation": "horizontal",
            "valueMode": "color",
            "namePlacement": "auto",
            "showUnfilled": True,
            "minVizWidth": 8,
            "minVizHeight": 16,
            "reduceOptions": {"calcs": ["lastNotNull"], "values": false}
        },
        "targets": [{
            "expr": expr,
            "legendFormat": legend_format,
            "instant": instant,
            "refId": "A",
        }],
    }
    if description:
        panel["description"] = description
    return panel

def make_query_variable(name, label, query_str, multi=True, include_all=True, regex=None):
    variable = {
        "allValue": ".*" if include_all else None,
        "current": {"selected": True, "text": ["All"], "value": ["$__all"]} if include_all else {"selected": False, "text": "", "value": ""},
        "definition": query_str,
        "includeAll": include_all,
        "label": label,
        "multi": multi,
        "name": name,
        "options": [],
        "query": {"query": query_str, "refId": "StandardVariableQuery"},
        "refresh": 1,
        "type": "query"
    }
    if regex is not None:
        variable["regex"] = regex
    return variable


def make_admin_down_variable():
    """Expose intentionally disabled interfaces on demand in the status table."""
    return {
        "current": {"selected": True, "text": "隐藏管理停用", "value": "0"},
        "hide": 0,
        "includeAll": False,
        "label": "接口范围",
        "multi": False,
        "name": "show_admin_down",
        "options": [
            {"selected": True, "text": "隐藏管理停用", "value": "0"},
            {"selected": False, "text": "显示管理停用", "value": "1"},
        ],
        "query": "隐藏管理停用 : 0,显示管理停用 : 1",
        "skipUrlSync": False,
        "type": "custom",
    }

def make_network_variables(
    multi_device=True,
    include_all_device=True,
    device_label="设备",
    include_hardware_inventory=False,
):
    site_filter = 'site_name=~"$site"'
    vendor_filter = 'vendor=~"$vendor"'
    role_filter = 'role=~"$role"'

    def target_expr(*filters):
        suffix = f',{",".join(filters)}' if filters else ""
        network = f'up{{{NETWORK_JOB}{suffix}}}'
        if not include_hardware_inventory:
            return network
        hardware = f'nexora_hw_sensor_info{{{HARDWARE_INVENTORY_JOB},asset_id!=""{suffix}}}'
        return f'({network} or {hardware})'

    role_query, role_regex = localized_role_variable_query(
        target_expr(site_filter, vendor_filter)
    )

    return [
        make_query_variable(
            "site", "站点",
            f'query_result(count by (site_name) ({target_expr()}))',
            regex='/.*site_name="([^"]+)".*/',
        ),
        make_query_variable(
            "vendor", "厂商",
            f'query_result(count by (vendor) ({target_expr(site_filter)}))',
            regex='/.*vendor="([^"]+)".*/',
        ),
        make_query_variable(
            "role", "角色",
            role_query,
            regex=role_regex,
        ),
        make_query_variable(
            "device", device_label,
            f'query_result(count by (hostname) ({target_expr(site_filter, vendor_filter, role_filter)}))',
            multi=multi_device,
            include_all=include_all_device,
            regex='/.*hostname="([^"]+)".*/',
        ),
    ]


def wireless_controller_targets(selector):
    # A controller can also be assigned a switching role in the topology.
    return (
        f'(up{{{selector},role="wireless_controller"}} or '
        f'(up{{{selector},asset_id!=""}} and on(asset_id) '
        f'nexora_hw_sensor_info{{{HARDWARE_INVENTORY_JOB},asset_id!="",component_class=~"wireless_(controller|access_point|ssid|radio)"}}))'
    )


def make_wireless_variables():
    """Select known ACs plus devices with locally discovered wireless hardware."""
    def wireless_targets(*, site=None, vendor=None, role=None):
        filters = []
        if site:
            filters.append(f'site_name=~"{site}"')
        if vendor:
            filters.append(f'vendor=~"{vendor}"')
        if role:
            filters.append(f'role=~"{role}"')
        suffix = f',{",".join(filters)}' if filters else ""
        return (
            f'(up{{{NETWORK_JOB},role="wireless_controller"{suffix}}} or '
            f'nexora_hw_sensor_info{{{HARDWARE_INVENTORY_JOB},component_class=~"wireless_.*"{suffix}}})'
        )

    role_query, role_regex = localized_role_variable_query(
        wireless_targets(site="$site", vendor="$vendor")
    )

    return [
        make_query_variable(
            "site", "站点",
            f'query_result(count by (site_name) {wireless_targets()})',
            regex='/.*site_name="([^\"]+)".*/',
        ),
        make_query_variable(
            "vendor", "厂商",
            f'query_result(count by (vendor) {wireless_targets(site="$site")})',
            regex='/.*vendor="([^\"]+)".*/',
        ),
        make_query_variable(
            "role", "角色",
            role_query,
            regex=role_regex,
        ),
        make_query_variable(
            "device", "AC 控制器",
            f'query_result(count by (hostname) {wireless_targets(site="$site", vendor="$vendor", role="$role")})',
            regex='/.*hostname="([^\"]+)".*/',
        ),
    ]

def make_interface_variables(
    multi_device=True,
    include_all_device=True,
    include_all_interface=True,
    interface_label="接口",
    device_label="设备",
    multi_interface=True,
    include_threshold_values=False,
    include_admin_down_selector=False,
    only_devices_with_interface_counters=False,
):
    vars = make_network_variables(multi_device=multi_device, include_all_device=include_all_device, device_label=device_label)
    if only_devices_with_interface_counters:
        device_variable = next(variable for variable in vars if variable["name"] == "device")
        counter_selector = (
            f'{{__name__=~"^(ifHCInOctets|ifInOctets)$",{NETWORK_JOB},'
            'site_name=~"$site",vendor=~"$vendor",role=~"$role"}'
        )
        device_query = f"query_result(count by (hostname) ({counter_selector}))"
        device_variable["definition"] = device_query
        device_variable["query"]["query"] = device_query
    vars.append(
        make_query_variable(
            "interface_role",
            INTERFACE_ROLE_LABEL,
            f'label_values({{__name__=~"ifName",{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"}}, interface_role)',
        )
    )
    if include_admin_down_selector:
        vars.append(make_admin_down_variable())
    vars.append(
        make_query_variable(
            "interface",
            interface_label,
            f'label_values({{__name__=~"ifName",{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device",interface_role=~"$interface_role"}}, ifName)',
            multi=multi_interface,
            include_all=include_all_interface
        )
    )
    if include_threshold_values:
        threshold_selector = (
            f'{{__name__=~"ifName",{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",'
            f'role=~"$role",hostname=~"$device",ifName=~"$interface",interface_role=~"$interface_role"}}'
        )
        for variable, label in (
            ("utilization_warn_pct", "预警阈值"),
            ("utilization_high_pct", "高位阈值"),
            ("utilization_critical_pct", "严重阈值"),
        ):
            vars.append(
                make_query_variable(
                    variable,
                    label,
                    f'label_values({threshold_selector}, {variable})',
                    multi=False,
                    include_all=False,
                )
            )
    return vars

# 1. Overview Dashboard
def build_overview_dashboard():
    sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    target_sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    inventory_sel = f'{HARDWARE_INVENTORY_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    wireless_inventory_sel = f'{inventory_sel},source_type=~"librenms_rule|librenms_mib_rule"'
    target_site_sel = f'{NETWORK_JOB},site_name!="",site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", sel)
    out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", sel)
    hardware_sel = 'asset_id!="",site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    hardware_info_labels = (
        "tenant_id, asset_id, sensor_key, sensor_name, group, index, "
        "component_class, source_id, hostname, site_name, vendor, role, platform"
    )

    def hardware_metric(metric):
        # Review #59: keep exactly one info series per sensor_key so a
        # renamed sensor cannot cause many-to-many matching errors.
        info = (
            f"topk by (tenant_id, asset_id, sensor_key) (1, max by ({hardware_info_labels}) "
            f"(nexora_hw_sensor_info{{{hardware_sel}}}))"
        )
        return (
            f"({metric}{{{hardware_sel}}} "
            "* on(tenant_id, asset_id, sensor_key) "
            "group_left(sensor_name, group, index, component_class, source_id) "
            f"({info}))"
        )

    cpu_metric = f'nexora_hw_cpu_usage_percent{{{hardware_sel}}}'
    memory_metric = f'nexora_hw_memory_usage_percent{{{hardware_sel}}}'
    temperature_metric = f'nexora_hw_temperature_celsius{{{hardware_sel}}}'
    cpu_expr = (
        "max by (tenant_id, asset_id, hostname, site_name, vendor, role, "
        "source_type, data_origin, component_class, window) "
        f"({cpu_metric})"
    )
    mem_expr = hardware_metric("nexora_hw_memory_usage_percent")
    temperature_expr = hardware_metric("nexora_hw_temperature_celsius")
    def online_metric_device_count(metric_expr):
        # Hardware inventory metrics come from LibreNMS' native projection.
        # Their coverage must not depend on the legacy network_snmp exporter
        # being online; absent samples should remain No Data, not zero.
        return f'count(count by (asset_id) ({metric_expr}))'

    ap_online_expr = (
        f'sum(nexora_wireless_sensor_value{{{wireless_inventory_sel},'
        'component_class="wireless_controller",sensor_class="ap-count"})'
    )
    client_online_by_device = wireless_clients_by_device(wireless_inventory_sel)
    client_online_expr = f"sum({client_online_by_device})"
    anomaly_rows = (
        f'((changes(ifOperStatus{{{sel}}}[24h]) > 0) '
        f'and on({INTERFACE_JOIN_LABELS}) (ifOperStatus{{{sel}}} == 2) '
        f'and on({INTERFACE_JOIN_LABELS}) '
        f'max by ({INTERFACE_JOIN_LABELS}) (ifAdminStatus{{{sel}}} == 1))'
        f' * on({INTERFACE_JOIN_LABELS}) group_left(ifName, {INTERFACE_PROFILE_LABELS}) '
        f'(max by ({INTERFACE_JOIN_LABELS}, ifName, {INTERFACE_PROFILE_LABELS}) '
        f'(ifName{{{sel}}} * 0 + 1))'
    )
    anomaly_fallback = interface_empty_fallback(f"ifOperStatus{{{sel}}}", anomaly_rows)
    hardware_asset_excludes = {
        "tenant_id": True,
        "device_id": True,
        "sensor_key": True,
        "component_class": True,
        "source_type": True,
        "source_id": True,
        "rule_version": True,
        "measurement_type": True,
    }
    cpu_overview_transform = clean_organize_transformation(
        "CPU 使用率 (%)",
        extra_renames={
            "source_type": "指标来源",
            "data_origin": "数据来源",
            "component_class": "组件范围",
            "window": "采样窗口",
        },
        extra_indices={
            "site_name": 0, "hostname": 1, "vendor": 2, "role": 3,
            "source_type": 4, "data_origin": 5, "component_class": 6,
            "window": 7, "Value": 8,
        },
        keep_asset_id=True,
        extra_excludes={
            **hardware_asset_excludes,
            "source_type": False,
            "component_class": False,
        },
    )
    hardware_sensor_transform = clean_organize_transformation(
        extra_renames={
            "sensor_name": "部件名称",
            "group": "部件分组",
        },
        extra_indices={
            "site_name": 0, "hostname": 1, "vendor": 2, "role": 3,
            "sensor_name": 4, "group": 5, "Value": 6,
        },
        keep_asset_id=True,
        extra_excludes={**hardware_asset_excludes, "window": True, "index": True},
    )

    panels = [
        stat_panel(
            1,
            "SNMP 抓取目标数",
            f'count(count by (instance) (up{{{target_sel}}}))',
            0, 0, 4, 3,
            description="当前 SNMP 抓取配置中的目标端点数，按采集目标去重；不代表 CMDB 全量纳管设备数。",
        ),
        stat_panel(
            2,
            "配置 SNMP 目标的站点数",
            f'count(count by (site_name) (up{{{target_site_sel}}}))',
            4, 0, 4, 3,
            description="至少配置一个 SNMP 抓取目标的站点数，不代表 CMDB 全量站点数。",
        ),
        stat_panel(
            3,
            "SNMP抓取成功目标数",
            f'count(count by (instance) (up{{{target_sel}}} == 1)) or on() ((count(up{{{target_sel}}}) > 0) * 0)',
            8, 0, 4, 3,
            description="最近一次成功抓取的 SNMP 目标数；不等同设备真实可达。",
        ),
        stat_panel(
            4, "在线终端数", client_online_expr, 12, 0, 4, 3,
        ),
        stat_panel(5, "采集接口总数", f"count(count by ({INTERFACE_JOIN_LABELS}) (ifOperStatus{{{sel}}}))", 16, 0, 4, 3),
        stat_panel(6, "近24h变动且当前 Down 接口数", f'count({anomaly_rows}) or on() ((count(ifOperStatus{{{sel}}}) > 0) * 0)', 20, 0, 4, 3, thresholds=[
            {"color": NEUTRAL_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 1},
            {"color": CRITICAL_COLOR, "value": 5}
        ], description="只统计已启用、当前 Down 且24小时内状态有变化的接口。"),
        timeseries_panel(7, "采集接口吞吐合计趋势", [
            {"expr": f"sum({in_rate}) * 8", "legendFormat": "入流量", "refId": "A"},
            {"expr": f"sum({out_rate}) * 8", "legendFormat": "出流量", "refId": "B"}
        ], 0, 3, 12, 8, unit="bps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description="采集接口双向吞吐之和；边界链路与 LAG 可能重复，不代表业务净流量。",
            color_overrides=[
            timeseries_color_override("byName", "入流量", INBOUND_COLOR),
            timeseries_color_override("byName", "出流量", OUTBOUND_COLOR),
        ]),
        timeseries_panel(8, "全网无线终端与 AP 规模趋势", [
            {"expr": f"sum({client_online_by_device})", "legendFormat": "控制器统计的在线终端", "refId": "A"},
            {"expr": ap_online_expr, "legendFormat": "在线 AP 总数", "refId": "B"}
        ], 12, 3, 12, 8, unit="short", legend_display_mode="list", legend_placement="bottom", legend_calcs=[]),
        table_panel(
            15, "设备 CPU 使用率 Top10", f"topk(10, {cpu_expr})", 0, 11, 8, 8,
            unit="percent",
            transformations=cpu_overview_transform,
            value_col_name="CPU 使用率 (%)",
            device_detail_link=True,
            description="按采集来源和组件范围分别展示，不把语义未经确认的来源合并；每个来源内按设备取最高 CPU 读数。",
        ),
        table_panel(
            16, "内存池使用率 Top10", f"topk(10, {mem_expr})", 8, 11, 8, 8,
            unit="percent",
            transformations=hardware_sensor_transform,
            value_col_name="数值",
            device_detail_link=True,
            description=None,
        ),
        table_panel(
            25, "温度传感器 Top10", f"topk(10, {temperature_expr})", 16, 11, 8, 8,
            unit="celsius",
            transformations=hardware_sensor_transform,
            value_col_name="数值",
            device_detail_link=True,
            description=None,
        ),
        table_panel(
            12, "设备总吞吐速率 Top10",
            f"topk(10, (sum by (tenant_id, asset_id, hostname, site_name, instance, vendor) ({in_rate} * 8) + sum by (tenant_id, asset_id, hostname, site_name, instance, vendor) ({out_rate} * 8)))",
            0, 19, 12, 8, unit="bps",
            transformations=clean_organize_transformation("总速率 (bit/s)"),
            value_col_name="总速率 (bit/s)",
            description="按近5分钟吞吐速率排序；这是速率，不是累计流量。",
        ),
        timeseries_panel(13, "错误/丢弃趋势", [
            {"expr": f"sum(rate(ifInErrors{{{sel}}}[5m])) + sum(rate(ifOutErrors{{{sel}}}[5m]))", "legendFormat": "错误包/秒", "refId": "A"},
            {"expr": f"sum(rate(ifInDiscards{{{sel}}}[5m])) + sum(rate(ifOutDiscards{{{sel}}}[5m]))", "legendFormat": "丢弃包/秒", "refId": "B"}
        ], 12, 19, 12, 8, unit="pps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[], color_overrides=[
            timeseries_color_override("byName", "错误包/秒", ERROR_COLOR),
            timeseries_color_override("byName", "丢弃包/秒", DISCARD_COLOR),
        ]),
        table_panel(
            14, "近24h状态变动且当前仍 Down Top20",
            f"topk(20, {anomaly_rows}) or {anomaly_fallback}",
            0, 27, 24, 8,
            transformations=clean_organize_transformation("24h变化次数"),
            value_col_name="24h变化次数",
            value_mappings=RECENT_CHANGE_VALUE_MAPPINGS,
            detail_link=True,
            description="只列当前 Down 且24小时内状态变动过的接口；长期 Down 不在此列。",
            map_interface_role=True,
        )
    ]

    panels = insert_section_rows(panels, [
        ("网络健康与规模", 0),
        ("趋势与设备健康", 3),
        ("设备资源热点", 11),
        ("流量排行与链路质量", 19),
        ("近期链路状态变动", 27),
    ])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "network", "overview"],
        "templating": {
            "list": make_network_variables()
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "01 网络总览",
        "description": "硬件概览使用 LibreNMS 规则采集后规范化的 nexora_hw_* 指标展示在线设备 CPU、内存池和温度传感器覆盖及热点排行。CPU 排行取各设备当前可用的最高读数。内存池和温度按各自部件排序。排行表点击设备名称可打开单设备详情。接口异常列表仅列出过去24小时状态有变化且当前仍为 Down 的管理启用接口；长期稳定 Down 的接口可在设备或接口详情查看。",
        "uid": "nexora-network-overview",
        "version": DASHBOARD_VERSION
    }

# 2. Network Device Detail Dashboard
def _current_sys_uptime_ticks(selector: str, *, collapse_asset_series: bool = False) -> str:
    """Return fresh, non-wrapped sysUpTime advanced to query evaluation time.

    TimeTicks wraps at 2^32. If the sample age would cross that boundary, the
    query must drop the value instead of displaying a fabricated uptime.
    """
    sample = f"last_over_time(sysUpTime{{{selector}}}[20m])"
    estimated_ticks = f"({sample} + (time() - timestamp({sample})) * 100)"
    guarded = f"({estimated_ticks} < 4294967296)"
    if collapse_asset_series:
        # A single asset can be scraped through multiple target labels. The
        # device detail Stat must reduce those samples to one field.
        return f"max by (tenant_id, asset_id) ({guarded})"
    return guarded


def build_device_dashboard():
    dev_sel = f'{NETWORK_JOB},asset_id="$asset_id",asset_id!=""'
    in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", dev_sel)
    out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", dev_sel)
    dev_if_join = filtered_interface_join(dev_sel)

    # The sensor info metric carries presentation labels. Keep its join unique
    # and match raw samples on the complete tenant/asset/sensor identity.
    info_labels = (
        "tenant_id, asset_id, sensor_key, sensor_name, group, index, "
        "component_class, source_id, hostname, site_name, vendor, platform, "
        "ent_physical_index, measured_entity_type"
    )
    info_filters = (
        'asset_id="$asset_id",asset_id!="",group=~"$hardware_group",'
        'sensor_name=~"$sensor_name",component_class=~"$component_class"'
    )

    def sensor_info(extra_filters=""):
        # Review #59: one info series per sensor_key.
        return (
            f"topk by (tenant_id, asset_id, sensor_key) (1, max by ({info_labels}) "
            f"(nexora_hw_sensor_info{{{info_filters}{extra_filters}}}))"
        )

    def hardware_metric(metric, extra_info_filters=""):
        return (
            f"({metric}{{asset_id=\"$asset_id\",asset_id!=\"\"}} "
            " * on(tenant_id, asset_id, sensor_key) "
            "group_left(sensor_name, group, index, component_class, source_id, hostname, site_name, vendor, platform, ent_physical_index, measured_entity_type) "
            f"({sensor_info(extra_info_filters)}))"
        )

    def hardware_summary_metric(metric, extra_info_filters="", *, with_label=True):
        if with_label:
            info = (
                "topk by (tenant_id, asset_id, sensor_key) (1, max by (tenant_id, asset_id, sensor_key, sensor_name, group) "
                f"(nexora_hw_sensor_info{{{info_filters}{extra_info_filters}}}))"
            )
            return (
                f"({metric}{{asset_id=\"$asset_id\",asset_id!=\"\"}} "
                " * on(tenant_id, asset_id, sensor_key) group_left(sensor_name, group) "
                f"({info}))"
            )
        info = (
            "max by (tenant_id, asset_id, sensor_key) "
            f"(nexora_hw_sensor_info{{{info_filters}{extra_info_filters}}})"
        )
        return (
            f"({metric}{{asset_id=\"$asset_id\",asset_id!=\"\"}} "
            f" * on(tenant_id, asset_id, sensor_key) ({info}))"
        )

    cpu = (
        "max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) "
        f"({hardware_metric('nexora_hw_cpu_usage_percent')})"
    )
    memory = hardware_metric("nexora_hw_memory_usage_percent")
    memory_used = hardware_metric("nexora_hw_memory_used_bytes")
    memory_total = hardware_metric("nexora_hw_memory_total_bytes")
    temperature = hardware_metric("nexora_hw_temperature_celsius")
    fan_speed_percent = hardware_metric("nexora_hw_fan_speed_percent")
    component_state = hardware_metric("nexora_hw_component_state")
    component_present = hardware_metric("nexora_hw_component_present")
    power = hardware_metric("nexora_hw_power_watts")
    optical_power = hardware_metric("nexora_hw_optical_power_dbm")

    optical_filter = ',group=~"(?i).*(transceiver|optical).*"'
    non_optical_filter = ',group!~"(?i).*(transceiver|optical).*"'
    non_optical_temp = hardware_metric(
        "nexora_hw_temperature_celsius", non_optical_filter
    )
    non_optical_temp_summary = hardware_summary_metric(
        "nexora_hw_temperature_celsius", non_optical_filter
    )
    optical_temp_summary = hardware_summary_metric(
        "nexora_hw_temperature_celsius", optical_filter
    )
    temperature_peak = (
        f"topk(1, {non_optical_temp_summary}) or on() topk(1, {optical_temp_summary})"
    )
    cpu_summary = hardware_summary_metric("nexora_hw_cpu_usage_percent")
    memory_summary = hardware_summary_metric("nexora_hw_memory_usage_percent")
    state_scalar = hardware_summary_metric("nexora_hw_component_state", with_label=False)
    cpu_top = f"topk(1, max by (tenant_id, asset_id, sensor_key, sensor_name, group) ({cpu_summary}))"
    memory_top = f"topk(1, {memory_summary})"
    abnormal_count = f"sum(({state_scalar} == bool 1) + ({state_scalar} == bool 2))"
    unknown_count = f"sum({state_scalar} == bool 3)"

    def details_transform(value_name=None):
        excludes = {
            "Time": True,
            "__name__": True,
            "tenant_id": True,
            "asset_id": True,
            "window": True,
            "sensor_key": True,
            "source_id": True,
            "source_type": True,
            "rule_version": True,
            "index": True,
            "ent_physical_index": True,
            "measured_entity_type": True,
            "measurement_type": True,
            "instance": True,
            "hostname": True,
            "site_name": True,
            "vendor": True,
            "platform": True,
        }
        rename = {
            "sensor_name": "部件名称",
            "group": "分组",
            "component_class": "部件类别",
            "unit": "单位",
        }
        order = {
            "sensor_name": 0,
            "group": 1,
            "component_class": 2,
            "unit": 3,
            "Value": 4,
        }
        if value_name:
            rename["Value"] = value_name
        return [{
            "id": "organize",
            "options": {
                "excludeByName": excludes,
                "indexByName": order,
                "renameByName": rename,
            },
        }]

    def current_table(pid, title, expr, x, y, w=12, *, unit="", value_name="当前值", description=None, mappings=None):
        return table_panel(
            pid,
            title,
            expr,
            x,
            y,
            w,
            8,
            unit=unit,
            transformations=details_transform(value_name),
            value_col_name=value_name,
            value_mappings=mappings,
            color_mapped_cells=bool(mappings),
            description=description,
        )

    state_mappings = [{
        "type": "value",
        "options": {
            "0": {"text": "正常", "color": HEALTHY_COLOR},
            "1": {"text": "警告", "color": WARNING_COLOR},
            "2": {"text": "严重", "color": CRITICAL_COLOR},
            "3": {"text": "未知", "color": NEUTRAL_COLOR},
        },
    }]
    identity_panel = table_panel(
        1,
        "设备身份与 SNMP 抓取状态",
        with_snmp_module_display(f"up{{{dev_sel}}}"),
        0,
        0,
        24,
        4,
        transformations=[{
            "id": "organize",
            "options": {
                "excludeByName": {
                    "Time": True,
                    "__name__": True,
                    "job": True,
                    "site_id": True,
                    "tenant_id": True,
                    "asset_id": True,
                    "snmp_module": False,
                },
                "indexByName": {
                    "hostname": 0, "instance": 1, "snmp_module": 2, "site_name": 3,
                    "vendor": 4, "platform": 5, "role": 6, "Value": 7,
                },
                "renameByName": {
                    "hostname": "设备名称", "instance": "采集目标", "snmp_module": "采集模块",
                    "site_name": "站点", "vendor": "厂商", "platform": "系统平台",
                    "role": "角色", "Value": "SNMP 抓取",
                },
            },
        }],
        value_col_name="SNMP 抓取",
        value_mappings=[{
            "type": "value",
            "options": {
                "0": {"text": "抓取失败", "color": CRITICAL_COLOR},
                "1": {"text": "抓取成功", "color": HEALTHY_COLOR},
            },
        }],
        color_mapped_cells=True,
        description="仅显示所选设备最近一次 SNMP 抓取结果；抓取失败不等于设备断电或网络不可达。",
    )
    cpu_gauge = gauge_panel(
        3,
        "最高 CPU 部件使用率",
        cpu_top,
        4,
        3,
        4,
        3,
        thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 70},
            {"color": CRITICAL_COLOR, "value": 85},
        ],
        description=None,
    )
    cpu_gauge["targets"][0]["legendFormat"] = "{{sensor_name}} · {{group}}"
    memory_gauge = gauge_panel(
        4,
        "最高内存池使用率",
        memory_top,
        8,
        3,
        4,
        3,
        thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 75},
            {"color": CRITICAL_COLOR, "value": 90},
        ],
        description=None,
    )
    memory_gauge["targets"][0]["legendFormat"] = "{{sensor_name}} · {{group}}"
    temp_stat = stat_panel(
        5,
        "最高温度",
        temperature_peak,
        12,
        3,
        4,
        3,
        unit="celsius",
        color=NEUTRAL_COLOR,
        description=None,
        graph_mode="none",
    )
    temp_stat["targets"][0]["legendFormat"] = "{{sensor_name}} · {{group}}"
    memory_pool_labels = (
        "tenant_id, asset_id, device_id, source_type, "
        "sensor_name, group, index, component_class"
    )
    memory_pool_join_labels = [
        "tenant_id", "asset_id", "device_id", "source_type",
        "sensor_name", "group", "index", "component_class",
    ]
    memory_detail_table = table_panel(
        14,
        "内存池当前读数",
        memory,
        12,
        30,
        12,
        8,
        targets=[
            {
                "expr": f"max by ({memory_pool_labels}) ({memory_used})",
                "format": "table", "instant": True, "refId": "A",
            },
            {
                "expr": f"max by ({memory_pool_labels}) ({memory_total})",
                "format": "table", "instant": True, "refId": "B",
            },
            {
                "expr": f"max by ({memory_pool_labels}) ({memory})",
                "format": "table", "instant": True, "refId": "C",
            },
        ],
        transformations=[
            {"id": "joinByLabels", "options": {"labels": memory_pool_join_labels}},
            {
                "id": "organize",
                "options": {
                    "excludeByName": {
                        "Time": True, "__name__": True, "tenant_id": True,
                        "device_id": True, "sensor_key": True, "source_type": True,
                        "source_id": True, "rule_version": True, "index": True,
                        "ent_physical_index": True, "measured_entity_type": True,
                        "measurement_type": True,
                        "hostname": True, "site_name": True, "vendor": True,
                        "platform": True, "role": True, "window": True, "asset_id": True,
                    },
                    "indexByName": {
                        "sensor_name": 0, "group": 1, "component_class": 2,
                        "Value #A": 3, "Value #B": 4, "Value #C": 5,
                    },
                    "renameByName": {
                        "sensor_name": "内存池",
                        "group": "分组",
                        "component_class": "部件类别",
                        "Value #A": "已用容量", "Value #B": "总容量",
                        "Value #C": "使用率 (%)",
                    },
                },
            },
        ],
        description="分别显示各内存池的已用容量、总容量和使用率。",
    )
    memory_detail_table["fieldConfig"]["overrides"].extend([
        {
            "matcher": {"id": "byName", "options": "已用容量"},
            "properties": [{"id": "unit", "value": "bytes"}],
        },
        {
            "matcher": {"id": "byName", "options": "总容量"},
            "properties": [{"id": "unit", "value": "bytes"}],
        },
        {
            "matcher": {"id": "byName", "options": "使用率 (%)"},
            "properties": [
                {"id": "unit", "value": "percent"},
                {"id": "min", "value": 0},
                {"id": "max", "value": 100},
                {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "gradient"}},
            ],
        },
    ])
    component_state_identity = (
        "tenant_id, asset_id, device_id, sensor_key, sensor_name, group, "
        "index, component_class"
    )
    component_state_join_labels = [
        "tenant_id", "asset_id", "device_id", "sensor_key", "sensor_name",
        "group", "index", "component_class",
    ]
    component_state_value_labels = f"{component_state_identity}, raw_state, state_description"
    # Review #16: raw_state/state_description come from the info series.
    component_state_info = (
        "max by (tenant_id, asset_id, sensor_key, raw_state, state_description) "
        '(nexora_hw_component_state_info{asset_id="$asset_id",asset_id!=""})'
    )
    component_state_described = (
        f"(max by ({component_state_value_labels}) "
        f"({component_state} * on(tenant_id, asset_id, sensor_key) group_left(raw_state, state_description) "
        f"{component_state_info}) "
        f"or on({component_state_identity}) max by ({component_state_identity}) ({component_state}))"
    )
    component_presence_expr = (
        f"(max by ({component_state_identity}) ({component_present}) "
        f"or on({component_state_identity}) "
        f"(max by ({component_state_identity}) ({component_state}) * 0 - 1))"
    )
    presence_state_mappings = [{
        "type": "value",
        "options": {
            "0": {"text": "未安装", "color": CRITICAL_COLOR},
            "1": {"text": "已安装", "color": HEALTHY_COLOR},
            "-1": {"text": "无法判断", "color": NEUTRAL_COLOR},
        },
    }]
    component_state_table = table_panel(
        17,
        "风扇、电源与部件状态、原始值及存在性",
        component_state,
        0,
        46,
        16,
        8,
        targets=[
            {
                "expr": component_state_described,
                "format": "table", "instant": True, "refId": "A",
            },
            {
                "expr": component_presence_expr,
                "format": "table", "instant": True, "refId": "B",
            },
        ],
        transformations=[
            {"id": "joinByLabels", "options": {"labels": component_state_join_labels}},
            {
                "id": "organize",
                "options": {
                    "excludeByName": {
                        "Time": True, "__name__": True, "tenant_id": True,
                        "device_id": True, "sensor_key": True, "source_type": True,
                        "source_id": True, "rule_version": True, "index": True,
                        "ent_physical_index": True, "measured_entity_type": True,
                        "measurement_type": True,
                        "hostname": True, "site_name": True, "vendor": True,
                        "platform": True, "role": True, "window": True, "asset_id": True,
                    },
                    "indexByName": {
                        "sensor_name": 0, "group": 1, "component_class": 2,
                        "raw_state": 3, "state_description": 4, "Value #A": 5,
                        "Value #B": 6,
                    },
                    "renameByName": {
                        "sensor_name": "部件名称",
                        "group": "分组",
                        "component_class": "部件类别",
                        "raw_state": "原始状态", "state_description": "状态说明",
                        "Value #A": "规范状态", "Value #B": "明确存在性",
                    },
                },
            },
        ],
        value_col_name="规范状态",
        value_mappings=state_mappings,
        extra_value_mappings={"明确存在性": presence_state_mappings},
        color_mapped_cells=True,
        description="未识别的状态显示原始值，不作健康判断。",
    )
    component_state_table["fieldConfig"]["overrides"].append({
        "matcher": {"id": "byName", "options": "明确存在性"},
        "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
    })
    panels = [
        identity_panel,
        stat_panel(
            2, "系统运行时长", f"{_current_sys_uptime_ticks(dev_sel, collapse_asset_series=True)} / 100", 0, 3, 4, 3,
            unit="dtdhms", color=NEUTRAL_COLOR, graph_mode="none", text_mode="value",
        ),
        cpu_gauge,
        memory_gauge,
        temp_stat,
        stat_panel(
            6, "异常部件数", abnormal_count, 16, 3, 4, 3,
            unit="short", thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
            description="无异常时显示 0；没有状态数据时显示 —。",
            graph_mode="none",
        ),
        stat_panel(
            7, "状态未知部件数", unknown_count, 20, 3, 4, 3,
            unit="short", color=NEUTRAL_COLOR,
            description="没有未知状态时显示 0；没有状态数据时显示 —。",
            graph_mode="none",
        ),
        timeseries_panel(
            8, "CPU 各部件使用率走势（最多10条）", [{
                "expr": f"topk(10, {cpu})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            0, 6, 12, 8, unit="percent",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            9, "各内存池使用率走势", [{
                "expr": f"max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) ({memory})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            12, 6, 12, 8, unit="percent",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            10, "板卡与环境温度走势", [{
                "expr": f"max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) ({non_optical_temp})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            0, 14, 12, 8, unit="celsius",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            32, "风扇转速百分比走势", [{
                "expr": f"max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) ({fan_speed_percent})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            12, 14, 12, 8, unit="percent",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            12, "电源功率读数走势", [{
                "expr": f"max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) ({power})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            0, 22, 12, 8, unit="watt",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            27, "光模块收发功率走势（dBm）", [{
                "expr": f"max by (tenant_id, asset_id, sensor_key, sensor_name, group, index, component_class) ({optical_power})",
                "legendFormat": "{{sensor_name}} · {{group}}",
                "refId": "A",
            }],
            12, 22, 12, 8, unit="suffix: dBm",
            legend_display_mode="list", legend_placement="bottom", legend_calcs=[],
            description=None,
        ),
        table_panel(
            23, "设备端口实时状态清单",
            f"ifOperStatus{{{dev_sel}}} {dev_if_join}",
            0, 30, 12, 8,
            transformations=clean_organize_transformation(
                "运行状态", interface_description_label="ifAlias"
            ),
            value_col_name="运行状态",
            value_mappings=STATUS_VALUE_MAPPINGS,
            color_mapped_cells=True,
            mapped_cell_mode="color-background",
            detail_link=True,
            description=None,
        ),
        timeseries_panel(
            25, "设备接口流量走势", [
                {
                    "expr": f"sum by (asset_id, hostname, ifName) ({in_rate} * 8 {dev_if_join})",
                    "legendFormat": "{{hostname}} / {{ifName}} 入流量",
                    "refId": "A",
                },
                {
                    "expr": f"sum by (asset_id, hostname, ifName) ({out_rate} * 8 {dev_if_join})",
                    "legendFormat": "{{hostname}} / {{ifName}} 出流量",
                    "refId": "B",
                },
            ],
            12, 30, 12, 8, unit="bps",
            color_overrides=[
                timeseries_color_override("byRegexp", ".*入流量$", INBOUND_COLOR),
                timeseries_color_override("byRegexp", ".*出流量$", OUTBOUND_COLOR),
            ],
            description=None,
        ),
        current_table(
            28, "光模块功率当前读数（dBm）", optical_power, 0, 38, 12,
            unit="suffix: dBm", value_name="光功率",
            description=None,
        ),
    ]
    # Reserve one additional grid row for the identity table and move all
    # following panels down with it, preserving the dashboard's row spacing.
    for panel in panels[1:]:
        grid = panel.get("gridPos") or {}
        grid["y"] = int(grid.get("y", 0)) + 1
    panels = insert_section_rows(
        panels,
        [
            ("设备身份与健康摘要", 0),
            ("硬件部件趋势", 7),
            ("接口诊断", 31),
        ],
    )
    for panel in panels:
        if panel.get("type") == "row" and panel.get("title") == "接口诊断":
            panel["id"] = 904
    panels = normalize_summary_cards(panels)

    asset_targets = (
        '(up{job="network_snmp",asset_id!="",site_name=~"$site",vendor=~"$vendor",role=~"$role"} '
        'or nexora_hw_sensor_info{job="platform_hardware_inventory",asset_id!="",'
        'site_name=~"$site",vendor=~"$vendor",role=~"$role"})'
    )
    asset_query = (
        'query_result(label_join(max by (tenant_id,asset_id,hostname,site_name,vendor,role) '
        f'{asset_targets}, "device_label", " · ", "hostname", "site_name", "vendor"))'
    )
    variables = make_network_variables(include_hardware_inventory=True)[:3]
    variables.extend([
        make_query_variable(
            "asset_id",
            "设备",
            asset_query,
            multi=False,
            include_all=False,
            regex='/.*asset_id="(?<value>[^"]+)".*device_label="(?<text>[^"]+)".*/',
        ),
        make_query_variable(
            "hardware_group",
            "部件分组",
            'label_values(nexora_hw_sensor_info{asset_id="$asset_id",asset_id!=""}, group)',
            multi=False,
            include_all=True,
        ),
        make_query_variable(
            "sensor_name",
            "部件",
            'label_values(nexora_hw_sensor_info{asset_id="$asset_id",asset_id!=""}, sensor_name)',
            multi=True,
            include_all=True,
        ),
        make_query_variable(
            "component_class",
            "部件类别",
            'label_values(nexora_hw_sensor_info{asset_id="$asset_id",asset_id!=""}, component_class)',
            multi=False,
            include_all=True,
        ),
    ])

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "network", "device"],
        "templating": {
            "list": variables
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "02 网络设备详情",
        "uid": "nexora-network-device",
        "version": DASHBOARD_VERSION
    }

# 3. Wireless Monitoring Dashboard
def build_wireless_dashboard():
    sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    inventory_sel = f'{HARDWARE_INVENTORY_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    wireless_inventory_sel = f'{inventory_sel},source_type=~"librenms_rule|librenms_mib_rule"'
    ac_targets = wireless_controller_targets(sel)
    wireless_interface_sel = sel
    wireless_interface_meta_sel = f'{wireless_interface_sel},ifName!=""'
    wireless_in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", wireless_interface_sel)
    wireless_out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", wireless_interface_sel)
    wireless_interface_join = (
        f"{filtered_interface_join(wireless_interface_meta_sel, alias_selector=wireless_interface_sel, fallback_status=False)} "
        f"and on({INTERFACE_JOIN_LABELS}) (ifAdminStatus{{{wireless_interface_meta_sel}}} == 1) "
        f"and on({INTERFACE_JOIN_LABELS}) (ifOperStatus{{{wireless_interface_meta_sel}}} == 1) "
        f"and on(tenant_id, asset_id, instance) ({ac_targets} == 1)"
    )
    wireless_total_rate = (
        f"max by (tenant_id,asset_id,site_name,hostname,instance,ifIndex,ifName,ifAlias) "
        f"(({wireless_in_rate} + {wireless_out_rate}) {wireless_interface_join}) * 8"
    )
    # Wireless hardware metrics use only the normalized inventory populated
    # from the pinned LibreNMS rule bundle.
    device_labels = WIRELESS_DEVICE_LABELS
    # Prefer collected per-AP state rows for AP totals and status counts.
    ap_state_selector = f'{wireless_inventory_sel},component_class="wireless_access_point"'
    # Review #16: AP state text is carried by nexora_hw_component_state_info.
    def ap_state_with(state_regex: str | None = None) -> str:
        state_filter = f',state_description=~"{state_regex}"' if state_regex else ""
        joined = (
            f"(nexora_hw_component_state{{{ap_state_selector}}} "
            "* on(tenant_id, asset_id, sensor_key) group_left(raw_state, state_description) "
            f"nexora_hw_component_state_info{{{ap_state_selector}{state_filter}}})"
        )
        if state_regex:
            return joined
        return (
            f"({joined} or on(tenant_id, asset_id, sensor_key) "
            f"nexora_hw_component_state{{{ap_state_selector}}})"
        )

    ap_state_rows = ap_state_with()
    ap_state_online_rows = ap_state_with("^(associated|run|online)$")
    ap_state_offline_rows = ap_state_with("^(deassociated|idle|down|disconnected|not_reported)$")
    ap_state_transition_rows = ap_state_with("^(join|joinConfirm|joining|joinack|download|config|data check|image load|downloading image)$")
    ap_state_unknown_rows = ap_state_with("^(unknown|unclassified)$")
    ap_state_known_rows = ap_state_with("^(associated|run|online|active|deassociated|idle|down|disconnected|not_reported|join|joinConfirm|joining|joinack|download|config|data check|image load|downloading image)$")
    ap_state_count = f"count by ({device_labels}) ({ap_state_rows})"
    ap_state_known_count = f"count by ({device_labels}) ({ap_state_known_rows})"
    ap_state_complete = (
        f'max by ({device_labels}) '
        f'(nexora_hw_capability_status{{{wireless_inventory_sel},component_class="wireless_access_point",coverage_complete="true"}})'
    )
    ap_state_detail_coverage = (
        f'(({ap_state_known_count}) == on({device_labels}) ({ap_state_count})) '
        f'and on({device_labels}) ({ap_state_complete})'
    )
    ap_state_online_count = f"count by ({device_labels}) ({ap_state_online_rows})"
    ap_state_offline_count = f"count by ({device_labels}) ({ap_state_offline_rows})"
    inventory_ap_online = f'sum by ({device_labels}) (nexora_wireless_sensor_value{{{wireless_inventory_sel},component_class="wireless_controller",sensor_class="ap-count"}})'
    reported_ap_online = inventory_ap_online
    ap_online_from_complete_details = (
        f"(({ap_state_online_count}) and on({device_labels}) ({ap_state_detail_coverage})) "
        f"or on({device_labels}) (({ap_state_detail_coverage}) * 0)"
    )
    ap_online = (
        f"({reported_ap_online} unless on({device_labels}) ({ap_state_detail_coverage})) "
        f"or on({device_labels}) ({ap_online_from_complete_details})"
    )
    ap_offline = (
        f"({ap_state_offline_count}) or on({device_labels}) "
        f"(({ap_state_detail_coverage}) * 0)"
    )
    clients = wireless_clients_by_device(wireless_inventory_sel)
    ac_status = f"max by (tenant_id,asset_id,instance) ({ac_targets})"
    ac_online = f"sum({ac_status})"
    ac_offline = f"sum(1 - {ac_status})"
    missing_wireless_data_note = "暂无数据不代表数量为 0。"
    ap_total_description = f"按控制器 AP 清单及最近一次完整采集保留的纳管身份计数；单次缺行不会缩减总数。{missing_wireless_data_note}"
    ap_online_description = "优先按 AP 状态统计；覆盖不完整时采用 LibreNMS 规则采集的控制器上报数。"
    ap_offline_description = "统计明确断连，以及完整采集后仍纳管但未上报状态的 AP；未上报状态会单独标记，不以总数减在线数推算。"
    ap_rank_labels = f"{device_labels},device_id,ap_id,ap_mac,ap_name,ap_ip,ap_model"
    ap_client_samples = f'nexora_wireless_sensor_value{{{wireless_inventory_sel},component_class="wireless_access_point",sensor_class="clients"}}'
    ap_client_rows = f"topk(20, max by ({ap_rank_labels}) ({ap_client_samples}))"
    ap_online_duration_samples = f'nexora_wireless_sensor_value{{{wireless_inventory_sel},component_class="wireless_access_point",sensor_class="ap-online-duration"}}'
    ap_online_duration_online = ap_state_with("^(associated|run|online|active|present)$")
    ap_online_duration_rows = (
        f"topk(20, (max by ({ap_rank_labels}) ({ap_online_duration_samples}) / 86400) "
        f"and on(device_id,ap_mac) ({ap_online_duration_online}))"
    )
    ap_state_distribution_rows = " or ".join(
        f'label_replace(({rows}) * 0 + 1, "ap_state", "{label}", "state_description", ".*")'
        for rows, label in (
            (ap_state_online_rows, "在线"),
            (ap_state_offline_rows, "离线"),
            (ap_state_transition_rows, "接入中"),
            (ap_state_unknown_rows, "未知"),
        )
    )
    ap_state_distribution = f"sum by (ap_state) ({ap_state_distribution_rows})"
    radio_utilization_labels = "site_name,vendor,role,hostname,ap_id,ap_name,radio_id"
    radio_utilization_samples = f'nexora_wireless_sensor_value{{{wireless_inventory_sel},component_class="wireless_radio",sensor_class="utilization"}}'
    radio_utilization_rows = f"max by ({radio_utilization_labels}) ({radio_utilization_samples})"
    high_utilization_radio_count = (
        f'count({radio_utilization_rows} >= 75) or on() '
        f'((count({radio_utilization_rows}) > 0) * 0)'
    )
    # Review #56: the backend never emits wireless_bss; radio rows carry clients.
    bss_client_rows = f'topk(20, nexora_wireless_sensor_value{{{wireless_inventory_sel},component_class="wireless_radio",sensor_class="clients"}})'
    ssid_client_rows = f"topk(20, {wireless_ssid_clients_by_device(wireless_inventory_sel)})"

    panels = [
        multi_value_stat(
            stat_panel(15, "AC 在线 / 离线", ac_online, 0, 0, 6, 3, color=HEALTHY_COLOR, no_value=NO_VALUE_TEXT,
                       description="在线只统计 up 值为 1 的无线控制器；离线为纳管 AC 数减去在线 AC 数；没有 AC 目标时显示无数据。"),
            [("在线", ac_online), ("离线", ac_offline)],
        ),
        multi_value_stat(
            stat_panel(1, "AP 纳管 / 在线 / 离线", f"sum({ap_state_count})", 6, 0, 9, 3, color=NEUTRAL_COLOR, no_value=NO_VALUE_TEXT,
                       description=f"{ap_total_description} {ap_online_description} {ap_offline_description}"),
            [("纳管", f"sum({ap_state_count})"), ("在线", f"sum({ap_online})"), ("离线", f"sum({ap_offline})")],
        ),
        stat_panel(4, "在线终端数", f"sum({clients})", 15, 0, 3, 3, color=NEUTRAL_COLOR, no_value=NO_VALUE_TEXT),
        stat_panel(5, "高利用率 Radio", high_utilization_radio_count, 18, 0, 3, 3, thresholds=OFFLINE_COUNT_THRESHOLDS, description="统计利用率达到 75% 的 Radio，仅用于定位热点。", no_value=NO_VALUE_TEXT),
        stat_panel(6, "平均 Radio 利用率", f"avg({radio_utilization_rows})", 21, 0, 3, 3, unit="percent", thresholds=UTILIZATION_THRESHOLDS, no_value=NO_VALUE_TEXT),
        row_panel(900, "趋势与 AP 状态", 3),
        timeseries_panel(7, "在线 AP 与关联终端趋势", [
            {"expr": f"sum({ap_online})", "legendFormat": "在线 AP", "refId": "A"},
            {"expr": f"sum({clients})", "legendFormat": "关联终端", "refId": "B"},
        ], 0, 4, 14, 7, unit="short", legend_display_mode="list", legend_placement="bottom", legend_calcs=[], color_overrides=[
            timeseries_color_override("byName", "在线 AP", HEALTHY_COLOR),
            timeseries_color_override("byName", "关联终端", CLIENT_COLOR),
        ]),
        bar_gauge_panel(
            8, "AP 状态分布", ap_state_distribution,
            14, 4, 10, 7, unit="short", legend_format="{{ap_state}}", max_value=None,
            thresholds=[], color=NEUTRAL_COLOR, color_overrides=[
                timeseries_color_override("byName", "在线", HEALTHY_COLOR),
                timeseries_color_override("byName", "离线", CRITICAL_COLOR),
                timeseries_color_override("byName", "接入中", WARNING_COLOR),
                timeseries_color_override("byName", "未知", UNKNOWN_COLOR),
            ], instant=True,
            description=None,
        ),
        row_panel(901, "AP 明细", 11),
        table_panel(
            9, "AP 当前状态明细",
            ap_state_rows,
            0, 12, 24, 9, unit="short",
            transformations=clean_organize_transformation(
                "状态",
                extra_renames={"ap_name": "AP 名称", "ap_ip": "AP 管理 IP", "ap_model": "型号", "state_description": "状态说明", "hostname": "所属 AC"},
                extra_indices={"ap_name": 0, "state_description": 1, "ap_ip": 2, "hostname": 3, "vendor": 4, "ap_model": 5},
                extra_excludes={"Value": True, "data_origin": True, "source_type": True, "measurement_type": True, "component_class": True, "source_id": True, "sensor_key": True, "window": True, "raw_state": True, "device_id": True, "ap_id": True, "ap_mac": True, "ap_serial": True, "platform": True, "discovery_status": True, "lifecycle_status": True, "instance": True, "rule_version": True},
            ),
            extra_value_mappings={"状态说明": AP_STATE_VALUE_MAPPINGS},
            extra_color_mapped_cells={"状态说明": "color-background"},
            description=f"展示最近一次完整 AP 清单中的纳管身份和状态；已知 AP 未上报时按离线显示。{missing_wireless_data_note}",
        ),
        table_panel(
            10, "AP 关联终端 Top 20",
            ap_client_rows,
            0, 21, 12, 9, unit="short",
            transformations=clean_organize_transformation(
                "终端数",
                extra_renames={"ap_name": "AP 名称", "ap_ip": "AP 管理 IP", "ap_model": "型号", "hostname": "所属 AC"},
                extra_indices={"ap_name": 0, "hostname": 1, "vendor": 2, "ap_ip": 3, "ap_model": 4, "Value": 5},
                extra_excludes={"source_type": True, "measurement_type": True, "component_class": True, "source_id": True, "sensor_key": True, "window": True, "unit": True, "device_id": True, "ap_id": True, "ap_mac": True, "ap_serial": True, "platform": True, "discovery_status": True, "lifecycle_status": True, "instance": True, "rule_version": True},
            ),
            value_col_name="终端数",
            description="按 AP 当前关联终端数从多到少排名；没有采集到终端数的 AP 不视为 0。",
        ),
        table_panel(
            22, "AP 在线时长 Top 20（天）",
            ap_online_duration_rows,
            12, 21, 12, 9, unit="none",
            transformations=clean_organize_transformation(
                "在线天数",
                extra_renames={"ap_name": "AP 名称", "ap_ip": "AP 管理 IP", "ap_model": "型号", "hostname": "所属 AC"},
                extra_indices={"ap_name": 0, "hostname": 1, "vendor": 2, "ap_ip": 3, "ap_model": 4, "Value": 5},
                extra_excludes={"source_type": True, "measurement_type": True, "component_class": True, "source_id": True, "sensor_key": True, "window": True, "unit": True, "device_id": True, "ap_id": True, "ap_mac": True, "ap_serial": True, "platform": True, "discovery_status": True, "lifecycle_status": True, "instance": True, "rule_version": True},
            ),
            value_col_name="在线天数",
            description="按在线 AP 时长排名（天）；H3C 为上电时长，Cisco 为加入控制器时长。",
        ),
        row_panel(902, "Radio 热点", 30),
        bar_gauge_panel(
            11, "Radio 利用率 Top 10", f"topk(10, {radio_utilization_rows})",
            0, 31, 24, 8, unit="percent", legend_format="{{hostname}} / {{ap_name}} / Radio {{radio_id}}",
            thresholds=UTILIZATION_THRESHOLDS, max_value=100, instant=True,
            description=None,
        ),
        row_panel(903, "SSID / BSS 客户端明细", 39),
        table_panel(
            12, "AP 射频（Radio）客户端 Top 20",
            bss_client_rows,
            0, 40, 12, 8, unit="short",
            transformations=clean_organize_transformation(
                "客户端数",
                extra_renames={"ap_name": "AP 名称", "radio_id": "Radio", "ssid": "SSID", "hostname": "所属 AC", "wlan_id": "WLAN ID"},
                extra_excludes={"source_type": True, "measurement_type": True, "component_class": True, "source_id": True, "sensor_key": True, "window": True, "device_id": True, "ap_id": True, "ap_mac": True, "ap_serial": True, "platform": True, "unit": True, "instance": True, "rule_version": True},
            ),
            description="按 AP 无线单元展示已采集的 BSS 客户端数；没有数据不代表数量为 0。",
        ),
        table_panel(
            13, "SSID 客户端 Top 20",
            ssid_client_rows,
            12, 40, 12, 8, unit="short",
            transformations=clean_organize_transformation(
                "客户端数",
                extra_renames={"ssid": "SSID"},
                extra_excludes={"instance": True, "rule_version": True},
            ),
            description="优先采用控制器 SSID 统计，缺失时按同名 BSS 汇总；暂无数据不代表数量为 0。",
        ),
        row_panel(906, "无线专网流量", 59),
        stat_panel(
            17, "AC 接口入向流量",
            f"sum({wireless_in_rate} {wireless_interface_join}) * 8",
            0, 60, 6, 4, unit="bps", color=INBOUND_COLOR,
            description="按 AC 在线接口计数器汇总，不拆分单终端流量。",
            no_value=NO_VALUE_TEXT,
        ),
        stat_panel(
            18, "AC 接口出向流量",
            f"sum({wireless_out_rate} {wireless_interface_join}) * 8",
            6, 60, 6, 4, unit="bps", color=OUTBOUND_COLOR,
            description="按 AC 在线接口计数器汇总，不拆分单终端流量。",
            no_value=NO_VALUE_TEXT,
        ),
        timeseries_panel(
            19, "无线 AC 接口流量趋势", [
                {
                    "expr": f"sum by (site_name,hostname) ({wireless_in_rate} {wireless_interface_join}) * 8",
                    "legendFormat": "{{hostname}} 入向", "refId": "A",
                },
                {
                    "expr": f"sum by (site_name,hostname) ({wireless_out_rate} {wireless_interface_join}) * 8",
                    "legendFormat": "{{hostname}} 出向", "refId": "B",
                },
            ],
            0, 64, 14, 10, unit="bps", legend_display_mode="list",
            legend_placement="bottom", legend_calcs=[], color_overrides=[
                timeseries_color_override("byRegexp", ".*入向$", INBOUND_COLOR),
                timeseries_color_override("byRegexp", ".*出向$", OUTBOUND_COLOR),
            ],
            description="按无线控制器 AC 汇总接口计数器，不表示单终端流量。",
        ),
        bar_gauge_panel(
            20, "AC 接口吞吐 Top 10", f"topk(10, {wireless_total_rate})",
            14, 60, 10, 14, unit="bps", legend_format="{{hostname}} / {{ifName}}",
            thresholds=[], max_value=None, color=INFO_COLOR, instant=True,
            description="按在线 AC 接口入向与出向吞吐之和排名。",
        ),
    ]

    panels = insert_section_rows(panels, [("无线覆盖与终端概览", 0)])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "network", "wireless"],
        "templating": {
            "list": make_wireless_variables()
        },
        "time": {"from": "now-15m", "to": "now"},
        "timezone": "browser",
        "title": "03 无线专网监控",
        "uid": "nexora-network-wireless",
        "version": DASHBOARD_VERSION
    }

# 4. Interface Traffic & Health Dashboard
def build_interface_dashboard():
    sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    if_metric_filter = f'{sel},ifName=~"$interface"'
    if_profile_filter = f'{if_metric_filter},interface_role=~"$interface_role"'
    in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", sel)
    out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", sel)
    state_if_join = filtered_interface_join(
        if_profile_filter,
        alias_selector=sel,
        fallback_status=False,
    )
    admin_enabled = f'(ifAdminStatus{{{if_metric_filter}}} == 1)'
    oper_up = f'(ifOperStatus{{{if_metric_filter}}} == 1)'
    # Traffic panels include enabled interfaces that are currently operational.
    # Health and stability panels retain state_if_join so they can show DOWN states.
    if_join = (
        f"{state_if_join} and on({INTERFACE_JOIN_LABELS}) {admin_enabled} "
        f"and on({INTERFACE_JOIN_LABELS}) {oper_up}"
    )
    error_rate = interface_rate_sum(["ifInErrors", "ifOutErrors"], sel, if_join)
    discard_rate = interface_rate_sum(["ifInDiscards", "ifOutDiscards"], sel, if_join)
    in_packets = interface_rate_sum(
        ["ifHCInUcastPkts", "ifHCInMulticastPkts", "ifHCInBroadcastPkts"], sel, if_join
    )
    out_packets = interface_rate_sum(
        ["ifHCOutUcastPkts", "ifHCOutMulticastPkts", "ifHCOutBroadcastPkts"], sel, if_join
    )
    total_packets = f"({in_packets} + {out_packets})"
    packet_denominator = f"(({total_packets}) > 0)"
    error_pct = f"(100 * ({error_rate}) / {packet_denominator})"
    discard_pct = f"(100 * ({discard_rate}) / {packet_denominator})"
    speed_bps = interface_utilization_capacity_bps_expr(if_metric_filter)
    util_in = interface_utilization_expr(in_rate, speed_bps)
    util_out = interface_utilization_expr(out_rate, speed_bps)
    profile_labels = "tenant_id, asset_id, instance, hostname, site_name, vendor, role, ifIndex, ifName, ifAlias, interface_role, utilization_warn_pct, utilization_high_pct, utilization_critical_pct"
    def max_across_directions(in_expr, out_expr):
        tagged = (
            f'label_replace({in_expr}, "direction", "in", "", "") or '
            f'label_replace({out_expr}, "direction", "out", "", "")'
        )
        return f"max by ({profile_labels}) ({tagged})"

    current_util = max_across_directions(f"{util_in} {if_join}", f"{util_out} {if_join}")
    history_util = interface_utilization_history_expr(
        counter_rate_expr("ifHCInOctets", "ifInOctets", if_metric_filter),
        counter_rate_expr("ifHCOutOctets", "ifOutOctets", if_metric_filter),
        speed_bps,
    )
    capacity_bps, capacity_rows = interface_capacity_table_queries(
        if_metric_filter, if_join, profile_labels, speed_bps, current_util,
        history=history_util,
    )
    quality_rows = (
        f'label_replace(({error_pct}), "quality_type", "错误包百分比", "", "") or '
        f'label_replace(({discard_pct}), "quality_type", "丢弃包百分比", "", "")'
    )
    packet_types = " or ".join(
        f'label_replace(({expr}), "packet_type", "{label}", "", "")'
        for expr, label in (
            (in_packets, "入向"),
            (out_packets, "出向"),
            (interface_rate_sum(["ifHCInUcastPkts", "ifHCOutUcastPkts"], sel, if_join), "单播"),
            (interface_rate_sum(["ifHCInMulticastPkts", "ifHCOutMulticastPkts"], sel, if_join), "组播"),
            (interface_rate_sum(["ifHCInBroadcastPkts", "ifHCOutBroadcastPkts"], sel, if_join), "广播"),
        )
    )
    observed_changes_24h = f"changes(ifOperStatus{{{if_metric_filter}}}[24h]) {state_if_join} and on({INTERFACE_JOIN_LABELS}) {admin_enabled}"
    observed_changes_7d = f"changes(ifOperStatus{{{if_metric_filter}}}[7d]) {state_if_join} and on({INTERFACE_JOIN_LABELS}) {admin_enabled}"
    # IF-MIB TimeTicks and sysUpTime wrap at 2^32 centiseconds. Modulo keeps
    # the elapsed seconds non-negative across one wrap (sampling gaps still
    # limit the flap count resolution).
    last_change_age_raw = (
        f"((({_current_sys_uptime_ticks(sel)} - on(tenant_id, asset_id, instance) group_right(ifIndex, ifName, ifAlias) ifLastChange{{{if_metric_filter}}}) "
        f"+ 4294967296) % 4294967296) / 100"
    )
    last_change_age = f"({last_change_age_raw}) {state_if_join} and on({INTERFACE_JOIN_LABELS}) {admin_enabled}"
    admin_status = f"ifAdminStatus{{{if_metric_filter}}}"
    selected_admin_status = (
        f"(({admin_status} != 2) or on({INTERFACE_JOIN_LABELS}) "
        f"(({admin_status} == 2) and on() (vector($show_admin_down) == 1)))"
    )
    status_admin_rows = f"({admin_status} and on({INTERFACE_JOIN_LABELS}) {selected_admin_status}) {state_if_join}"
    status_oper_rows = (
        f"(ifOperStatus{{{if_metric_filter}}} and on({INTERFACE_JOIN_LABELS}) {selected_admin_status}) {state_if_join}"
    )
    rate_identity = "tenant_id, asset_id, hostname, site_name, instance, ifIndex, ifName, ifAlias"
    in_rate_top10 = f"topk(10, max by ({rate_identity}) ({in_rate} {if_join}) * 8)"
    out_rate_top10 = f"topk(10, max by ({rate_identity}) ({out_rate} {if_join}) * 8)"

    panels = [
        row_panel(901, "实时流量与吞吐", 0),
        stat_panel(1, "接口入流量", f"sum({in_rate} {if_join}) * 8", 0, 1, 6, 3, unit="bps", color=INBOUND_COLOR),
        stat_panel(2, "接口出流量", f"sum({out_rate} {if_join}) * 8", 6, 1, 6, 3, unit="bps", color=OUTBOUND_COLOR),
        stat_panel(3, "错误包速率", f"sum({error_rate})", 12, 1, 6, 3, unit="pps", color=ERROR_COLOR),
        stat_panel(4, "丢弃包速率", f"sum({discard_rate})", 18, 1, 6, 3, unit="pps", color=DISCARD_COLOR),
        timeseries_panel(5, "接口流量趋势", [
            {"expr": f"sum by (tenant_id, asset_id, hostname, site_name, ifName) ({in_rate} * 8 {if_join})", "legendFormat": "{{site_name}} / {{hostname}} / {{ifName}} 入向", "refId": "A"},
            {"expr": f"sum by (tenant_id, asset_id, hostname, site_name, ifName) ({out_rate} * 8 {if_join})", "legendFormat": "{{site_name}} / {{hostname}} / {{ifName}} 出向", "refId": "B"},
        ], 0, 4, 24, 7, unit="bps", legend_display_mode="table", legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"], color_overrides=[
            timeseries_color_override("byRegexp", ".*入向$", INBOUND_COLOR),
            timeseries_color_override("byRegexp", ".*出向$", OUTBOUND_COLOR),
        ]),
        row_panel(902, "容量与利用率", 11),
        table_panel(
            7, "入向利用率 Top20",
            f"topk(20, {util_in} {if_join})",
            0, 12, 12, 7, unit="percent",
            transformations=clean_organize_transformation("利用率 (%)", interface_description_label="ifAlias"),
            value_col_name="利用率 (%)", gauge=True, thresholds=UTILIZATION_THRESHOLDS, detail_link=True,
        ),
        table_panel(
            8, "出向利用率 Top20",
            f"topk(20, {util_out} {if_join})",
            12, 12, 12, 7, unit="percent",
            transformations=clean_organize_transformation("利用率 (%)", interface_description_label="ifAlias"),
            value_col_name="利用率 (%)", gauge=True, thresholds=UTILIZATION_THRESHOLDS, detail_link=True,
        ),
        row_panel(905, "当前速率热点", 19),
        bar_gauge_panel(
            17, "近5分钟入向速率 Top10", in_rate_top10,
            0, 20, 12, 7, unit="bps",
            legend_format="{{site_name}} / {{hostname}} / {{ifName}}",
            thresholds=[], max_value=None, color=INBOUND_COLOR, instant=True,
            description=None,
        ),
        bar_gauge_panel(
            18, "近5分钟出向速率 Top10", out_rate_top10,
            12, 20, 12, 7, unit="bps",
            legend_format="{{site_name}} / {{hostname}} / {{ifName}}",
            thresholds=[], max_value=None, color=OUTBOUND_COLOR, instant=True,
            description=None,
        ),
        row_panel(903, "链路质量", 27),
        table_panel(
            9, "错误包 / 丢弃包百分比 Top20",
            f"topk(20, ({quality_rows}))",
            0, 28, 12, 7, unit="percent",
            transformations=[{
                "id": "organize", "options": {
                    "excludeByName": {"Time": True, "__name__": True, "ifIndex": True, "instance": True, "direction": True, "ifDescr": True},
                    "renameByName": {"quality_type": "质量指标", "ifName": "接口全称", "ifAlias": "接口描述", "hostname": "设备名称", "site_name": "站点", "vendor": "厂商", "role": "设备角色", "interface_role": INTERFACE_ROLE_LABEL, "utilization_warn_pct": "预警阈值 (%)", "utilization_high_pct": "高位阈值 (%)", "utilization_critical_pct": "严重阈值 (%)", "Value": "百分比 (%)"},
                },
            }],
            value_col_name="百分比 (%)", detail_link=True,
        ),
        timeseries_panel(10, "错误与丢弃包速率", [
            {"expr": f"sum by (hostname, site_name) ({error_rate})", "legendFormat": "{{site_name}} / {{hostname}} 错误 PPS", "refId": "A"},
            {"expr": f"sum by (hostname, site_name) ({discard_rate})", "legendFormat": "{{site_name}} / {{hostname}} 丢弃 PPS", "refId": "B"},
        ], 12, 28, 12, 7, unit="pps", color_overrides=[
            timeseries_color_override("byRegexp", ".*错误 PPS$", ERROR_COLOR),
            timeseries_color_override("byRegexp", ".*丢弃 PPS$", DISCARD_COLOR),
        ]),
        row_panel(904, "接口状态", 35),
        table_panel(
            14, "接口管理与运行状态",
            status_admin_rows,
            0, 36, 24, 7,
            targets=[
                {"expr": status_admin_rows, "format": "table", "instant": True, "refId": "A"},
                {"expr": status_oper_rows, "format": "table", "instant": True, "refId": "B"},
            ],
            transformations=[{
                "id": "joinByLabels",
                "options": {"labels": [
                    "instance", "hostname", "site_name", "vendor", "role", "ifIndex", "ifName", "ifAlias",
                    "interface_role", "utilization_warn_pct", "utilization_high_pct", "utilization_critical_pct",
                ]},
            }] + clean_organize_transformation(
                "运行状态",
                extra_renames={"Value #A": "管理状态", "Value #B": "运行状态"},
                extra_indices={"Value #A": 11, "Value #B": 12},
                interface_description_label="ifAlias",
            ),
            value_col_name="运行状态", value_mappings=STATUS_VALUE_MAPPINGS,
            color_mapped_cells=True, mapped_cell_mode="color-background", detail_link=True,
            extra_value_mappings={"管理状态": ADMIN_STATUS_VALUE_MAPPINGS},
            description="仅将管理启用且运行 Down 的接口列为异常候选。",
        ),
    ]

    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "network", "interface"],
        "templating": {
            "list": make_interface_variables(include_admin_down_selector=True)
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "04 接口流量与健康",
        "description": "流量与利用率只统计管理状态启用且运行状态 UP 的接口。健康表默认隐藏管理停用接口，运行 DOWN 的接口作为异常候选；管理停用接口可通过“接口范围”切换显示。接口用途显示“用途待确认”表示 CMDB 尚未配置该端口的用途，不代表接口异常。",
        "uid": "nexora-network-interface",
        "version": DASHBOARD_VERSION
    }

# 4a. Interface detail drill-down dashboard
def build_interface_detail_dashboard():
    base_sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"${{device:regex}}"'
    # Raw SNMP samples no longer carry mutable profile labels. Filter interface
    # identity on the raw series and apply role/profile filtering on ifName via
    # the metadata join below.
    sel = f'{base_sel},ifName=~"${{interface:regex}}"'
    profile_sel = f'{sel},interface_role=~"$interface_role"'
    in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", sel)
    out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", sel)
    join = filtered_interface_join(profile_sel, alias_selector=base_sel, fallback_status=False)
    error_rate = interface_rate_sum(["ifInErrors", "ifOutErrors"], sel, join)
    discard_rate = interface_rate_sum(["ifInDiscards", "ifOutDiscards"], sel, join)
    in_packets = interface_rate_sum(["ifHCInUcastPkts", "ifHCInMulticastPkts", "ifHCInBroadcastPkts"], sel, join)
    out_packets = interface_rate_sum(["ifHCOutUcastPkts", "ifHCOutMulticastPkts", "ifHCOutBroadcastPkts"], sel, join)
    total_packets = f"({in_packets} + {out_packets})"
    packet_denominator = f"(({total_packets}) > 0)"
    error_pct = f"(100 * ({error_rate}) / {packet_denominator})"
    discard_pct = f"(100 * ({discard_rate}) / {packet_denominator})"
    speed = interface_utilization_capacity_bps_expr(sel)
    util_in = interface_utilization_expr(in_rate, speed)
    util_out = interface_utilization_expr(out_rate, speed)
    labels = "tenant_id, asset_id, instance, hostname, site_name, vendor, role, ifIndex, ifName, ifAlias, interface_role, utilization_warn_pct, utilization_high_pct, utilization_critical_pct"
    interface_detail_labels = labels
    deduplicate_interface_series = lambda expression: f"max by ({interface_detail_labels}) ({expression})"
    current = f"max by ({labels}) (label_replace({util_in} {join}, \"direction\", \"in\", \"\", \"\") or label_replace({util_out} {join}, \"direction\", \"out\", \"\", \"\"))"
    history = interface_utilization_history_expr(in_rate, out_rate, speed)
    capacity_bps, capacity_rows = interface_capacity_table_queries(sel, join, labels, speed, current, history=history)
    packets_by_type = " or ".join(
        f'label_replace(({expr}), "packet_type", "{name}", "", "")'
        for expr, name in (
            (in_packets, "入向"),
            (out_packets, "出向"),
            (interface_rate_sum(["ifHCInUcastPkts", "ifHCOutUcastPkts"], sel, join), "单播"),
            (interface_rate_sum(["ifHCInMulticastPkts", "ifHCOutMulticastPkts"], sel, join), "组播"),
            (interface_rate_sum(["ifHCInBroadcastPkts", "ifHCOutBroadcastPkts"], sel, join), "广播"),
        )
    )
    quality = (
        f'label_replace(({error_pct}), "quality_type", "错误包百分比", "", "") or '
        f'label_replace(({discard_pct}), "quality_type", "丢弃包百分比", "", "")'
    )
    observed_changes_24h = deduplicate_interface_series(f"changes(ifOperStatus{{{sel}}}[24h]) {join}")
    observed_changes_7d = deduplicate_interface_series(f"changes(ifOperStatus{{{sel}}}[7d]) {join}")
    uptime_sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"${{device:regex}}"'
    last_change_age_raw = (
        f"((({_current_sys_uptime_ticks(uptime_sel)} "
        f"- on(tenant_id, asset_id, instance) group_right(ifIndex, ifName, ifAlias) ifLastChange{{{sel}}}) "
        f"+ 4294967296) % 4294967296) / 100"
    )
    last_change_age = deduplicate_interface_series(f"({last_change_age_raw}) {join}")
    warn = "$utilization_warn_pct"
    high = "$utilization_high_pct"
    critical = "$utilization_critical_pct"
    threshold_state = (
        f"(({current} >= {critical}) * 0 + 3) or "
        f"((({current} < {critical}) and ({current} >= {high})) * 0 + 2) or "
        f"((({current} < {high}) and ({current} >= {warn})) * 0 + 1) or "
        f"(({current} < {warn}) * 0)"
    )
    threshold_state_mappings = [{
        "type": "value",
        "options": {
            "0": {"text": "正常", "color": HEALTHY_COLOR},
            "1": {"text": "警告", "color": WARNING_COLOR},
            "2": {"text": "高", "color": HIGH_COLOR},
            "3": {"text": "严重", "color": CRITICAL_COLOR},
        },
    }]

    # Review #51: snmp_exporter vendor optical modules are no longer compiled
    # (m0279 retired the custom profiles). Use the native hardware inventory
    # series, scoped to the selected device; the sensor name carries the port.
    optical_identity = "tenant_id, asset_id, sensor_key, sensor_name, group, hostname, site_name, vendor"
    optical_info = (
        f"topk by (tenant_id, asset_id, sensor_key) (1, max by ({optical_identity}) "
        f'(nexora_hw_sensor_info{{{HARDWARE_INVENTORY_JOB},asset_id!="",hostname=~"${{device:regex}}",site_name=~"$site"}}))'
    )
    optical_power = (
        f"max by ({optical_identity}) ("
        f"nexora_hw_optical_power_dbm{{{HARDWARE_INVENTORY_JOB},asset_id!=\"\"}}"
        " * on(tenant_id, asset_id, sensor_key) group_left(sensor_name, group, hostname, site_name, vendor) "
        f"{optical_info})"
    )

    panels = [
        row_panel(901, "实时状态与流量", 0),
        stat_panel(1, "入向带宽", f"sum({in_rate} {join}) * 8", 0, 1, 4, 3, unit="bps", color=INBOUND_COLOR),
        stat_panel(2, "出向带宽", f"sum({out_rate} {join}) * 8", 4, 1, 4, 3, unit="bps", color=OUTBOUND_COLOR),
        stat_panel(3, "入向利用率", f"max({util_in} {join})", 8, 1, 4, 3, unit="percent", thresholds=UTILIZATION_THRESHOLDS),
        stat_panel(4, "出向利用率", f"max({util_out} {join})", 12, 1, 4, 3, unit="percent", thresholds=UTILIZATION_THRESHOLDS),
        stat_panel(5, "错误包速率", f"sum({error_rate})", 16, 1, 4, 3, unit="pps", color=ERROR_COLOR),
        stat_panel(6, "丢弃包速率", f"sum({discard_rate})", 20, 1, 4, 3, unit="pps", color=DISCARD_COLOR),
        timeseries_panel(7, "接口流量走势", [
            {"expr": deduplicate_interface_series(f"{in_rate} * 8 {join}"), "legendFormat": "{{ifName}} 入向带宽", "refId": "A"},
            {"expr": deduplicate_interface_series(f"{out_rate} * 8 {join}"), "legendFormat": "{{ifName}} 出向带宽", "refId": "B"},
        ], 0, 4, 24, 7, unit="bps", color_overrides=[
            timeseries_color_override("byRegexp", ".*入向带宽$", INBOUND_COLOR),
            timeseries_color_override("byRegexp", ".*出向带宽$", OUTBOUND_COLOR),
        ]),
        timeseries_panel(15, "入向 / 出向利用率走势", [
            {"expr": deduplicate_interface_series(f"{util_in} {join}"), "legendFormat": "{{ifName}} 入向利用率", "refId": "A"},
            {"expr": deduplicate_interface_series(f"{util_out} {join}"), "legendFormat": "{{ifName}} 出向利用率", "refId": "B"},
        ], 0, 11, 24, 7, unit="percent", color_overrides=[
            timeseries_color_override("byRegexp", ".*入向利用率$", INBOUND_COLOR),
            timeseries_color_override("byRegexp", ".*出向利用率$", OUTBOUND_COLOR),
        ]),
        row_panel(902, "容量画像", 18),
        table_panel(
            8, "当前 / 24h 峰值 / 24h P95 利用率", capacity_rows, 0, 19, 12, 7, unit="percent",
            transformations=[{
                "id": "organize", "options": {
                    "excludeByName": {"Time": True, "__name__": True, "ifIndex": True, "instance": True, "direction": True, "ifDescr": True},
                    "renameByName": {"capacity_stat": "指标", "ifName": "接口全称", "ifAlias": "接口描述", "hostname": "设备名称", "site_name": "站点", "vendor": "厂商", "role": "设备角色", "interface_role": INTERFACE_ROLE_LABEL, "utilization_warn_pct": "预警阈值 (%)", "utilization_high_pct": "高位阈值 (%)", "utilization_critical_pct": "严重阈值 (%)", "Value": "利用率 (%)", "capacity_status": "缺失原因"},
                    "indexByName": {"ifName": 0, "capacity_stat": 1, "Value": 2, "capacity_status": 3},
                },
            }],
            value_col_name="利用率 (%)", gauge=True, thresholds=UTILIZATION_THRESHOLDS,
            description=INTERFACE_UTILIZATION_CAPACITY_DESCRIPTION,
        ),
        table_panel(
            17, "利用率计算带宽", capacity_bps, 12, 19, 12, 7, unit="bps",
            transformations=clean_organize_transformation(
                "带宽 (bps)", interface_description_label="ifAlias",
                extra_renames=INTERFACE_CAPACITY_COLUMN_NAMES,
                extra_indices=INTERFACE_CAPACITY_COLUMN_ORDER,
            ),
            value_col_name="带宽 (bps)",
            description=INTERFACE_CAPACITY_TABLE_DESCRIPTION,
        ),
        timeseries_panel(9, "入向 / 出向 / 单播 / 组播 / 广播 PPS", [
            {"expr": f"sum by (packet_type) ({packets_by_type})", "legendFormat": "{{packet_type}} PPS", "refId": "A"},
        ], 0, 27, 12, 7, unit="pps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[], color_overrides=[
            timeseries_color_override("byRegexp", "入向 PPS", INBOUND_COLOR),
            timeseries_color_override("byRegexp", "出向 PPS", OUTBOUND_COLOR),
            timeseries_color_override("byRegexp", "单播 PPS", PPS_COLOR),
            timeseries_color_override("byRegexp", "组播 PPS", MULTICAST_COLOR),
            timeseries_color_override("byRegexp", "广播 PPS", BROADCAST_COLOR),
        ]),
        timeseries_panel(10, "错误 / 丢弃包速率走势", [
            {"expr": f"sum({error_rate})", "legendFormat": "错误 PPS", "refId": "A"},
            {"expr": f"sum({discard_rate})", "legendFormat": "丢弃 PPS", "refId": "B"},
        ], 12, 27, 12, 7, unit="pps", color_overrides=[
            timeseries_color_override("byRegexp", ".*错误 PPS$", ERROR_COLOR),
            timeseries_color_override("byRegexp", ".*丢弃 PPS$", DISCARD_COLOR),
        ]),
        row_panel(903, "质量与稳定性", 26),
        row_panel(904, "接口状态", 41),
        table_panel(
            11, "错误包 / 丢弃包百分比", quality, 0, 34, 12, 7, unit="percent",
            transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True, "__name__": True, "instance": True, "ifIndex": True, "ifDescr": True}, "renameByName": {"quality_type": "质量指标", "ifName": "接口全称", "ifAlias": "接口描述", "hostname": "设备名称", "site_name": "站点", "Value": "百分比 (%)"}}}],
            value_col_name="百分比 (%)",
        ),
        table_panel(
            12, "采样观测到的接口状态变化：24h / 7d",
            observed_changes_24h, 12, 34, 12, 7,
            targets=[{"expr": observed_changes_24h, "format": "table", "instant": True, "refId": "A"}, {"expr": observed_changes_7d, "format": "table", "instant": True, "refId": "B"}],
            transformations=[{"id": "joinByLabels", "options": {"labels": ["tenant_id", "asset_id", "instance", "hostname", "site_name", "ifIndex", "ifName", "ifAlias", "interface_role"]}}, {"id": "organize", "options": {"excludeByName": {"Time": True, "instance": True, "ifIndex": True, "ifDescr": True}, "renameByName": {"ifName": "接口全称", "ifAlias": "接口描述", "hostname": "设备名称", "site_name": "站点", "Value #A": "24h 观测变化", "Value #B": "7d 观测变化"}}}],
            value_col_name="24h 观测变化",
            description="按采样记录统计状态变化；采样间隔内未观测到的反复切换无法恢复。",
        ),
        table_panel(
            13, "距上次接口状态变化时间", last_change_age, 0, 42, 12, 7, unit="s",
            transformations=clean_organize_transformation("距上次变化 (秒)", interface_description_label="ifAlias"),
            value_col_name="距上次变化 (秒)",
        ),
        table_panel(
            14, "接口运行状态", deduplicate_interface_series(f"ifOperStatus{{{sel}}} {join}"), 12, 42, 12, 7,
            transformations=clean_organize_transformation("运行状态", interface_description_label="ifAlias"),
            value_col_name="运行状态", value_mappings=STATUS_VALUE_MAPPINGS, color_mapped_cells=True,
        ),
        row_panel(905, "CMDB 利用率阈值判断", 49),
        table_panel(
            16, "当前利用率状态（按接口配置阈值）", threshold_state, 0, 50, 24, 7,
            transformations=clean_organize_transformation("阈值状态", interface_description_label="ifAlias"),
            value_col_name="阈值状态", value_mappings=threshold_state_mappings,
            color_mapped_cells=True,
        ),
        row_panel(906, "光模块功率（SNMP DOM）", 57),
        table_panel(
            18, "当前接收 / 发送光功率", optical_power, 0, 58, 24, 7,
            unit="dBm", value_col_name="光功率 (dBm)",
            transformations=[{
                "id": "organize", "options": {
                    "excludeByName": {"Time": True, "__name__": True, "tenant_id": True, "asset_id": True, "sensor_key": True},
                    "indexByName": {"site_name": 0, "hostname": 1, "vendor": 2, "sensor_name": 3, "group": 4, "Value": 5},
                    "renameByName": {"site_name": "站点", "hostname": "设备名称", "vendor": "厂商", "sensor_name": "光模块传感器", "group": "分组", "Value": "光功率 (dBm)"},
                },
            }],
            description="所选设备硬件采集的实测光功率，传感器名含端口；阈值因模块而异。",
        ),
        timeseries_panel(19, "接收 / 发送光功率趋势", [
            {"expr": optical_power, "legendFormat": "{{hostname}} / {{sensor_name}}", "refId": "A"},
        ], 0, 65, 24, 8, unit="dBm"),
    ]
    panels = normalize_summary_cards(panels)
    return {
        "annotations": {"list": []}, "editable": false, "fiscalYearStartMonth": 0,
        "graphTooltip": 1, "id": None, "links": [], "panels": panels,
        "refresh": "1m", "schemaVersion": 39,
        "tags": ["nexora", "network", "interface", "detail"],
        "templating": {"list": make_interface_variables(
            multi_device=False,
            include_all_device=False,
            include_all_interface=True,
            multi_interface=False,
            include_threshold_values=True,
            only_devices_with_interface_counters=False,
        )},
        "time": {"from": "now-24h", "to": "now"}, "timezone": "browser",
        "title": "09 接口详情",
        "description": "从网络总览或接口排行进入，链接会携带站点、设备、接口筛选和时间范围。“用途待确认”表示 CMDB 尚未配置该端口的用途，不代表接口异常。",
        "uid": "nexora-interface-detail", "version": DASHBOARD_VERSION,
    }

# 5. Monitoring Engine Health Dashboard
def build_health_dashboard():
    panels = [
        stat_panel(1, "SNMP 在线目标", f"count(count by (instance, snmp_module) (up{{{NETWORK_JOB}}} == 1)) or on() ((count(up{{{NETWORK_JOB}}}) > 0) * 0)", 0, 0, 6, 4, description="按采集目标计数：每台设备的每个 SNMP 模块各算一个。"),
        stat_panel(2, "SNMP 失败目标", f"count(count by (instance, snmp_module) (up{{{NETWORK_JOB}}} == 0)) or on() ((count(up{{{NETWORK_JOB}}}) > 0) * 0)", 6, 0, 6, 4, description="按采集目标计数：每台设备的每个 SNMP 模块各算一个。", thresholds=[{"color": NEUTRAL_COLOR, "value": None}, {"color": CRITICAL_COLOR, "value": 1}]),
        stat_panel(3, "平均 SNMP 采集耗时", f"avg(scrape_duration_seconds{{{NETWORK_JOB}}})", 12, 0, 6, 4, unit="s"),
        stat_panel(4, "最大 SNMP 采集耗时", f"max(scrape_duration_seconds{{{NETWORK_JOB}}})", 18, 0, 6, 4, unit="s", thresholds=[{"color": NEUTRAL_COLOR, "value": None}, {"color": WARNING_COLOR, "value": 5}, {"color": CRITICAL_COLOR, "value": 15}]),
        timeseries_panel(5, "各设备 SNMP 采集耗时趋势 (秒)", [
            {"expr": with_snmp_module_display(f"scrape_duration_seconds{{{NETWORK_JOB}}}"), "legendFormat": "{{site_name}} / {{hostname}} / {{snmp_module}}", "refId": "A"}
        ], 0, 4, 12, 8, unit="s", legend_display_mode="list", legend_calcs=[]),
        timeseries_panel(6, "抓取样本量趋势", [
            {"expr": with_snmp_module_display(f"scrape_samples_scraped{{{NETWORK_JOB}}}"), "legendFormat": "{{site_name}} / {{hostname}} / {{snmp_module}}", "refId": "A"}
        ], 12, 4, 12, 8, unit="short", legend_display_mode="list", legend_calcs=[]),
        table_panel(
            7, "采集失败设备清单", with_snmp_module_display(f"up{{{NETWORK_JOB}}} == 0"), 0, 12, 12, 8,
            transformations=clean_organize_transformation("探测状态", show_snmp_module=True)
        ),
        table_panel(
            8, "采集最慢目标排行 Top 10", with_snmp_module_display(f"topk(10, scrape_duration_seconds{{{NETWORK_JOB}}})"), 12, 12, 12, 8, unit="s",
            value_col_name="采集耗时 (秒)",
            transformations=clean_organize_transformation("采集耗时 (秒)", show_snmp_module=True)
        )
    ]

    # Hardware metric coverage is a collection-health signal, so it lives here
    # rather than on the 01 overview (one card per metric family).
    panels.extend(
        stat_panel(pid, title, f'count(count by (asset_id) ({metric}{{asset_id!=""}}))', x, 20, 8, 4)
        for pid, title, metric, x in (
            (9, "CPU 指标覆盖设备数", "nexora_hw_cpu_usage_percent", 0),
            (10, "内存指标覆盖设备数", "nexora_hw_memory_usage_percent", 8),
            (11, "温度指标覆盖设备数", "nexora_hw_temperature_celsius", 16),
        )
    )
    panels = insert_section_rows(panels, [
        ("SNMP 采集概览", 0),
        ("采集性能趋势", 4),
        ("异常目标定位", 12),
        ("硬件指标覆盖", 20),
    ])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "monitoring", "health"],
        "templating": {"list": []},
        "time": {"from": "now-1h", "to": "now"},
        "timezone": "browser",
        "title": "05 SNMP 采集健康",
        "uid": "nexora-monitoring-health",
        "version": DASHBOARD_VERSION
    }

# 6. Internet Outbound & WAN Dashboard
def build_outbound_dashboard():
    # IF-MIB has no authoritative WAN-role label.  Require an explicit device
    # and interface selection instead of silently treating every port as WAN.
    base_sel = f'{NETWORK_JOB},site_name=~"$site",vendor=~"$vendor",role=~"$role",hostname=~"$device"'
    sel = f'{base_sel},ifName=~"$interface"'
    profile_sel = f'{sel},interface_role=~"$interface_role"'
    in_rate = counter_rate_expr("ifHCInOctets", "ifInOctets", sel)
    out_rate = counter_rate_expr("ifHCOutOctets", "ifOutOctets", sel)
    if_join = filtered_interface_join(profile_sel, alias_selector=base_sel, fallback_status=False)
    error_rate = interface_rate_sum(["ifInErrors", "ifOutErrors"], sel, if_join)
    discard_rate = interface_rate_sum(["ifInDiscards", "ifOutDiscards"], sel, if_join)
    error_and_discard_rate = interface_rate_sum(
        ["ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards"],
        sel,
        if_join,
    )
    # Review #55: same capacity rule as the 04/09 interface dashboards (SVI
    # carrier bandwidth, saturated ifSpeed excluded), and the WAN contract
    # utilization wins where a dedicated A endpoint is configured.
    speed_bps = interface_utilization_capacity_bps_expr(sel)
    snmp_util_in = interface_utilization_expr(in_rate, speed_bps)
    snmp_util_out = interface_utilization_expr(out_rate, speed_bps)

    def contract_first(snmp_util: str, direction: str) -> str:
        contract = (
            "max by (tenant_id, asset_id, ifIndex) "
            f'(nexora_wan_endpoint_contract_utilization_percent{{direction="{direction}"}})'
        )
        return (
            f"(({snmp_util} * 0 + on(tenant_id, asset_id, ifIndex) group_left {contract})"
            f" or {snmp_util})"
        )

    util_in = contract_first(snmp_util_in, "download")
    util_out = contract_first(snmp_util_out, "upload")
    oldest_sample_age = (
        f"max(time() - max_over_time((timestamp(ifName{{{profile_sel}}}))[6h:1m]))"
    )
    utilization_capacity_interfaces = (
        f"count({speed_bps} {if_join}) or on() "
        f"((count(ifName{{{profile_sel}}}) > 0) * 0)"
    )

    panels = [
        stat_panel(1, "出口总入向实时带宽", f"sum({in_rate} {if_join}) * 8", 0, 0, 4, 4, unit="bps", color=INBOUND_COLOR),
        stat_panel(2, "出口总出向实时带宽", f"sum({out_rate} {if_join}) * 8", 4, 0, 4, 4, unit="bps", color=OUTBOUND_COLOR),
        stat_panel(3, "出口最高入向利用率", f"max({util_in} {if_join})", 8, 0, 4, 4, unit="percent", thresholds=UTILIZATION_THRESHOLDS, description="优先专线合同带宽利用率，否则按接口有效容量计算；容量缺失时显示暂无采集数据。"),
        stat_panel(4, "出口最高出向利用率", f"max({util_out} {if_join})", 12, 0, 4, 4, unit="percent", thresholds=UTILIZATION_THRESHOLDS, description="优先专线合同带宽利用率，否则按接口有效容量计算；容量缺失时显示暂无采集数据。"),
        stat_panel(5, "出口链路错误与丢弃总速率", f"sum({error_rate} + {discard_rate})", 16, 0, 4, 4, unit="pps", thresholds=[
            {"color": NEUTRAL_COLOR, "value": None}, {"color": WARNING_COLOR, "value": 10}, {"color": CRITICAL_COLOR, "value": 100}
        ]),
        stat_panel(6, "筛选接口数", f"count(count by ({INTERFACE_JOIN_LABELS}) (ifOperStatus{{{sel}}} {if_join})) or on() ((count(ifOperStatus{{{sel}}}) > 0) * 0)", 20, 0, 4, 4, unit="none"),
        stat_panel(15, "最旧接口样本年龄", oldest_sample_age, 0, 4, 12, 3, unit="s", thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 120},
            {"color": CRITICAL_COLOR, "value": 300},
        ], description="在最近 6 小时内查找所选接口的最新 ifName 采样；显示所选接口中最旧样本的年龄。无样本时保持暂无采集数据。"),
        stat_panel(16, "可计算利用率的接口数", utilization_capacity_interfaces, 12, 4, 12, 3, unit="none", color=NEUTRAL_COLOR, description="有有效容量（含 VLAN 承载带宽）的所选接口数；为 0 时利用率不显示。"),
        timeseries_panel(7, "出口设备入向流量趋势", [
            {"expr": f"sum by (tenant_id, asset_id, hostname, site_name) ({in_rate} * 8 {if_join})", "legendFormat": "{{site_name}} / {{hostname}} 入向", "refId": "A"}
        ], 0, 9, 12, 8, unit="bps", color_overrides=[
            timeseries_color_override("byRegexp", ".*入向$", INBOUND_COLOR),
        ]),
        timeseries_panel(8, "出口设备出向流量趋势", [
            {"expr": f"sum by (tenant_id, asset_id, hostname, site_name) ({out_rate} * 8 {if_join})", "legendFormat": "{{site_name}} / {{hostname}} 出向", "refId": "A"}
        ], 12, 9, 12, 8, unit="bps", color_overrides=[
            timeseries_color_override("byRegexp", ".*出向$", OUTBOUND_COLOR),
        ]),
        timeseries_panel(9, "出口端口入向利用率 Top 10", [
            {"expr": f"topk(10, {util_in} {if_join})", "legendFormat": "{{site_name}} / {{hostname}} / {{ifName}} 入向", "refId": "A"}
        ], 0, 17, 12, 8, unit="percent", color_overrides=[
            timeseries_color_override("byRegexp", ".*入向$", INBOUND_COLOR),
        ]),
        timeseries_panel(10, "出口端口出向利用率 Top 10", [
            {"expr": f"topk(10, {util_out} {if_join})", "legendFormat": "{{site_name}} / {{hostname}} / {{ifName}} 出向", "refId": "A"}
        ], 12, 17, 12, 8, unit="percent", color_overrides=[
            timeseries_color_override("byRegexp", ".*出向$", OUTBOUND_COLOR),
        ]),
        timeseries_panel(11, "出口链路错误与丢弃时序 (PPS)", [
            {"expr": f"sum by (hostname, site_name) ({error_rate})", "legendFormat": "{{site_name}} / {{hostname}} 错包/秒", "refId": "A"},
            {"expr": f"sum by (hostname, site_name) ({discard_rate})", "legendFormat": "{{site_name}} / {{hostname}} 丢弃/秒", "refId": "B"}
        ], 0, 25, 24, 8, unit="pps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[], color_overrides=[
            timeseries_color_override("byRegexp", ".*错包/秒$", ERROR_COLOR),
            timeseries_color_override("byRegexp", ".*丢弃/秒$", DISCARD_COLOR),
        ]),
        table_panel(
            12, "出口端口入向利用率排行 Top 10",
            f"topk(10, {util_in} {if_join})",
            0, 33, 12, 8, unit="percent",
            transformations=clean_organize_transformation("带宽利用率", interface_description_label="ifAlias"),
            value_col_name="带宽利用率",
            gauge=True,
            thresholds=UTILIZATION_THRESHOLDS,
        ),
        table_panel(
            13, "出口端口出向利用率排行 Top 10",
            f"topk(10, {util_out} {if_join})",
            12, 33, 12, 8, unit="percent",
            transformations=clean_organize_transformation("带宽利用率", interface_description_label="ifAlias"),
            value_col_name="带宽利用率",
            gauge=True,
            thresholds=UTILIZATION_THRESHOLDS,
        ),
        table_panel(
            14, "出口端口错误与丢弃排行 Top 10",
            f"topk(10, {error_and_discard_rate})",
            0, 41, 24, 8, unit="pps",
            transformations=clean_organize_transformation("错误/丢弃率 (pps)", interface_description_label="ifAlias"),
            value_col_name="错误/丢弃率 (pps)"
        )
    ]

    panels = insert_section_rows(panels, [
        ("出口接口概览", 0),
        ("采样质量", 4),
        ("进出流量趋势", 9),
        ("端口利用率热点", 17),
        ("链路质量与异常排行", 25),
    ])
    panels = normalize_summary_cards(panels)
    for panel in panels:
        grid_pos = panel.get("gridPos")
        if grid_pos:
            grid_pos["y"] = int(grid_pos.get("y", 0)) + 3
    panels.append({
        "id": 17,
        "title": "读取提示",
        "type": "text",
        "gridPos": {"h": 3, "w": 24, "x": 0, "y": 0},
        "options": {
            "mode": "markdown",
            "content": (
                "先选出口设备和确认过的出口接口。`0 b/s` 表示已采集到零流量；"
                "`暂无采集数据` 表示当前筛选和时间范围内没有有效样本。\n\n"
                "利用率还需要接口状态及 `ifHighSpeed` / `ifSpeed` 容量样本；"
                "缺少容量时会保留为无数据，不折算成 `0%`。接口用途为`未分类`时，"
                "请在接口资料中补充用途标签，系统不会根据接口名称猜测。"
            ),
        },
    })
    panels.sort(key=lambda panel: (panel.get("gridPos", {}).get("y", 0), panel.get("gridPos", {}).get("x", 0)))

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "network", "outbound", "wan"],
        "templating": {
            "list": make_interface_variables(
                include_all_device=False,
                include_all_interface=False,
                interface_label="出口接口",
                device_label="出口设备",
            )
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "06 互联网出口与 WAN（需选择出口接口）",
        "description": "此大盘必须先选择出口设备和一个或多个已确认的 WAN 接口；不会默认把全部设备或全部端口当作互联网出口。",
        "uid": "nexora-network-outbound",
        "version": DASHBOARD_VERSION
    }

def build_linux_dashboard():
    srv_sel = 'job="linux_servers",site_name=~"$site",hostname=~"$device"'
    panels = [
        stat_panel(1, "受纳管 Linux 主机数", f'count(count by (hostname) (up{{{srv_sel}}}))', 0, 0, 4, 4, unit="none"),
        stat_panel(2, "系统平均运行时长", f'avg(time() - node_boot_time_seconds{{{srv_sel}}})', 4, 0, 4, 4, unit="dtdhms", graph_mode="none"),
        stat_panel(3, "平均 CPU 使用率", f'avg(100 - (avg by (site_name, hostname) (rate(node_cpu_seconds_total{{{srv_sel},mode="idle"}}[5m])) * 100))', 8, 0, 4, 4, unit="percent", thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 70},
            {"color": CRITICAL_COLOR, "value": 85}
        ]),
        stat_panel(4, "平均物理内存利用率", f'avg((1 - (node_memory_MemAvailable_bytes{{{srv_sel}}} / node_memory_MemTotal_bytes{{{srv_sel}}})) * 100)', 12, 0, 4, 4, unit="percent", thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 80},
            {"color": CRITICAL_COLOR, "value": 90}
        ]),
        stat_panel(5, "TCP 活跃连接总数", f'sum(node_netstat_Tcp_CurrEstab{{{srv_sel}}})', 16, 0, 4, 4, unit="none"),
        stat_panel(6, "已打开文件句柄数", f'sum(node_filefd_allocated{{{srv_sel}}})', 20, 0, 4, 4, unit="short", thresholds=[
            {"color": NEUTRAL_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 20000},
            {"color": CRITICAL_COLOR, "value": 100000}
        ]),

        timeseries_panel(7, "CPU 各状态利用率走势 (%)", [
            {"expr": f'100 - (avg by (site_name, hostname) (rate(node_cpu_seconds_total{{{srv_sel},mode="idle"}}[5m])) * 100)', "legendFormat": "{{site_name}} / {{hostname}} 整机 CPU 利用率 (%)", "refId": "A"},
            {"expr": f'avg by (site_name, hostname) (rate(node_cpu_seconds_total{{{srv_sel},mode="user"}}[5m])) * 100', "legendFormat": "{{site_name}} / {{hostname}} 用户态 (%)", "refId": "B"},
            {"expr": f'avg by (site_name, hostname) (rate(node_cpu_seconds_total{{{srv_sel},mode="system"}}[5m])) * 100', "legendFormat": "{{site_name}} / {{hostname}} 系统态 (%)", "refId": "C"},
            {"expr": f'avg by (site_name, hostname) (rate(node_cpu_seconds_total{{{srv_sel},mode="iowait"}}[5m])) * 100', "legendFormat": "{{site_name}} / {{hostname}} I/O 等待 (%)", "refId": "D"}
        ], 0, 4, 12, 8, unit="percent", legend_display_mode="list", legend_placement="bottom", legend_calcs=[]),

        timeseries_panel(8, "物理内存与交换分区分布走势", [
            {"expr": f'node_memory_MemTotal_bytes{{{srv_sel}}} - node_memory_MemAvailable_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 内存已用量", "refId": "A"},
            {"expr": f'node_memory_MemAvailable_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 可用物理内存", "refId": "B"},
            {"expr": f'node_memory_Cached_bytes{{{srv_sel}}} + node_memory_Buffers_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 缓冲与缓存", "refId": "C"},
            {"expr": f'node_memory_SwapTotal_bytes{{{srv_sel}}} - node_memory_SwapFree_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 交换分区已用量", "refId": "D"},
            {"expr": f'node_memory_MemTotal_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 物理内存总量", "refId": "E"}
        ], 12, 4, 12, 8, unit="bytes", legend_display_mode="list", legend_placement="bottom", legend_calcs=[]),

        timeseries_panel(9, "系统平均负载走势（1 / 5 / 15 分钟）", [
            {"expr": f'node_load1{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 1分钟负载", "refId": "A"},
            {"expr": f'node_load5{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 5分钟负载", "refId": "B"},
            {"expr": f'node_load15{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 15分钟负载", "refId": "C"},
            {"expr": f'count by (site_name, hostname) (node_cpu_seconds_total{{{srv_sel},mode="idle"}})', "legendFormat": "{{site_name}} / {{hostname}} 逻辑 CPU 核心数 (阈值参考)", "refId": "D"}
        ], 0, 12, 12, 8, unit="short", legend_display_mode="list", legend_placement="bottom", legend_calcs=[]),

        timeseries_panel(10, "磁盘读写吞吐速率（字节/秒）", [
            {"expr": f'sum by (site_name, hostname, device) (rate(node_disk_read_bytes_total{{{srv_sel},device!~"loop.*|ram.*"}}[5m]))', "legendFormat": "{{site_name}} / {{hostname}} - {{device}} 读吞吐", "refId": "A"},
            {"expr": f'sum by (site_name, hostname, device) (rate(node_disk_written_bytes_total{{{srv_sel},device!~"loop.*|ram.*"}}[5m]))', "legendFormat": "{{site_name}} / {{hostname}} - {{device}} 写吞吐", "refId": "B"}
        ], 12, 12, 12, 8, unit="Bps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[]),

        table_panel(
            11, "主机磁盘空间利用率 Top 10",
            f'topk(10, max by (hostname, mountpoint) ((1 - (node_filesystem_avail_bytes{{{srv_sel},fstype!~"tmpfs|iso9660|squashfs",fstype!=""}} / node_filesystem_size_bytes{{{srv_sel}}})) * 100))',
            0, 20, 12, 8, unit="percent",
            value_col_name="磁盘使用率",
            transformations=clean_organize_transformation("磁盘使用率", {"mountpoint": "挂载点"})
        ),

        timeseries_panel(12, "服务器网卡流量走势 (bps)", [
            {"expr": f'sum by (site_name, hostname, device) (rate(node_network_receive_bytes_total{{{srv_sel},device!~"lo|docker.*|veth.*|br-.*"}}[5m]) * 8)', "legendFormat": "{{site_name}} / {{hostname}} - {{device}} 接收 (bps)", "refId": "A"},
            {"expr": f'sum by (site_name, hostname, device) (rate(node_network_transmit_bytes_total{{{srv_sel},device!~"lo|docker.*|veth.*|br-.*"}}[5m]) * 8)', "legendFormat": "{{site_name}} / {{hostname}} - {{device}} 发送 (bps)", "refId": "B"}
        ], 12, 20, 12, 8, unit="bps", legend_display_mode="list", legend_placement="bottom", legend_calcs=[], color_overrides=[
            timeseries_color_override("byRegexp", ".*接收.*", INBOUND_COLOR),
            timeseries_color_override("byRegexp", ".*发送.*", OUTBOUND_COLOR),
        ]),

        table_panel(
            13, "主机 TCP 活跃连接数 Top 10",
            f'topk(10, sum by (hostname) (node_netstat_Tcp_CurrEstab{{{srv_sel}}}))',
            0, 28, 12, 8, unit="none",
            transformations=clean_organize_transformation("活跃连接数")
        ),
        timeseries_panel(14, "系统进程调度与阻塞情况", [
            {"expr": f'node_procs_running{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 正在运行进程数", "refId": "A"},
            {"expr": f'node_procs_blocked{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 阻塞/等待I/O进程数", "refId": "B"}
        ], 12, 28, 12, 8, unit="short", legend_display_mode="list", legend_placement="bottom", legend_calcs=[])
    ]

    panels = insert_section_rows(panels, [
        ("Linux 主机概览", 0),
        ("CPU 与内存", 4),
        ("系统负载与磁盘 I/O", 12),
        ("磁盘空间、网络与会话", 20),
    ])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "server", "linux", "metrics"],
        "templating": {
            "list": [
                make_query_variable(
                    "site", "站点",
                    'query_result(count by (site_name) (up{job="linux_servers"}))',
                    regex='/.*site_name="([^"]+)".*/',
                ),
                make_query_variable(
                    "device", "服务器",
                    'query_result(count by (hostname) (up{job="linux_servers",site_name=~"$site"}))',
                    regex='/.*hostname="([^"]+)".*/',
                ),
            ]
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "07 Linux 服务器监控",
        "uid": "nexora-linux-metrics",
        "version": DASHBOARD_VERSION
    }

WINDOWS_KEY_SERVICES_DEFAULT = (
    "(?i)(w32time|eventlog|dnscache|dhcp|lanmanserver|lanmanworkstation|winrm|termservice|"
    "w3svc|mssqlserver|sqlserveragent|mssql\\$.*|sqlagent\\$.*|ntds|dns|kdc|netlogon|sshd)"
)


def make_windows_key_services_variable():
    """Review #63: only list services the operator marks as key (regex textbox)."""
    return {
        "type": "textbox",
        "name": "key_services",
        "label": "关键服务（正则）",
        "query": WINDOWS_KEY_SERVICES_DEFAULT,
        "current": {"selected": False, "text": WINDOWS_KEY_SERVICES_DEFAULT, "value": WINDOWS_KEY_SERVICES_DEFAULT},
        "options": [{"selected": True, "text": WINDOWS_KEY_SERVICES_DEFAULT, "value": WINDOWS_KEY_SERVICES_DEFAULT}],
        "hide": 0,
        "skipUrlSync": False,
        "description": "按 windows_exporter 的服务名匹配，留空格式请用 .*",
    }


def build_windows_dashboard():
    srv_sel = 'job="windows_servers",site_name=~"$site",hostname=~"$device"'
    panels = [
        stat_panel(1, "受纳管 Windows 主机数", f'count(count by (hostname) (up{{{srv_sel}}}))', 0, 0, 6, 4, unit="none"),
        stat_panel(2, "平均 CPU 使用率", f'avg(100 - (avg by (site_name, hostname) (rate(windows_cpu_time_total{{{srv_sel},mode="idle"}}[5m])) * 100))', 6, 0, 6, 4, unit="percent", thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 70},
            {"color": CRITICAL_COLOR, "value": 85}
        ]),
        stat_panel(3, "平均物理内存使用率", f'avg((1 - ((windows_memory_physical_free_bytes{{{srv_sel}}} or windows_os_physical_memory_free_bytes{{{srv_sel}}}) / (windows_memory_physical_total_bytes{{{srv_sel}}} or windows_cs_physical_memory_bytes{{{srv_sel}}}))) * 100)', 12, 0, 6, 4, unit="percent", thresholds=[
            {"color": HEALTHY_COLOR, "value": None},
            {"color": WARNING_COLOR, "value": 80},
            {"color": CRITICAL_COLOR, "value": 90}
        ]),
        stat_panel(4, "远程桌面活跃会话", f'sum(windows_terminal_services_active_sessions{{{srv_sel}}})', 18, 0, 6, 4, unit="none"),

        timeseries_panel(5, "CPU 占用率走势 (%)", [
            {"expr": f'100 - (avg by (site_name, hostname) (rate(windows_cpu_time_total{{{srv_sel},mode="idle"}}[5m])) * 100)', "legendFormat": "{{site_name}} / {{hostname}} CPU 利用率 (%)", "refId": "A"}
        ], 0, 4, 12, 8, unit="percent"),
        timeseries_panel(6, "物理内存分配与提交走势", [
            {"expr": f'(windows_memory_physical_total_bytes{{{srv_sel}}} or windows_cs_physical_memory_bytes{{{srv_sel}}}) - (windows_memory_physical_free_bytes{{{srv_sel}}} or windows_os_physical_memory_free_bytes{{{srv_sel}}})', "legendFormat": "{{site_name}} / {{hostname}} 物理内存已用", "refId": "A"},
            {"expr": f'(windows_memory_physical_free_bytes{{{srv_sel}}} or windows_os_physical_memory_free_bytes{{{srv_sel}}})', "legendFormat": "{{site_name}} / {{hostname}} 可用物理内存", "refId": "B"},
            {"expr": f'windows_memory_committed_bytes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 已提交虚拟内存", "refId": "C"},
            {"expr": f'(windows_memory_physical_total_bytes{{{srv_sel}}} or windows_cs_physical_memory_bytes{{{srv_sel}}})', "legendFormat": "{{site_name}} / {{hostname}} 物理内存总量", "refId": "D"}
        ], 12, 4, 12, 8, unit="bytes"),

        table_panel(
            7, "逻辑磁盘剩余空间最低 Top 10",
            f'bottomk(10, min by (hostname, volume) ((windows_logical_disk_free_bytes{{{srv_sel}}} / windows_logical_disk_size_bytes{{{srv_sel}}}) * 100))',
            0, 12, 12, 8, unit="percent",
            value_col_name="剩余空间 (%)",
            transformations=clean_organize_transformation("剩余空间 (%)", {"volume": "盘符"})
        ),
        timeseries_panel(8, "系统进程数与线程数", [
            {"expr": f'windows_system_processes{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 进程数", "refId": "A"},
            {"expr": f'windows_system_threads{{{srv_sel}}}', "legendFormat": "{{site_name}} / {{hostname}} 线程数", "refId": "B"}
        ], 12, 12, 12, 8, unit="short"),

        timeseries_panel(9, "网卡收发流量走势 (bps)", [
            {"expr": f'sum by (site_name, hostname, nic) (rate(windows_net_bytes_received_total{{{srv_sel}}}[5m]) * 8)', "legendFormat": "{{site_name}} / {{hostname}} - {{nic}} 接收", "refId": "A"},
            {"expr": f'sum by (site_name, hostname, nic) (rate(windows_net_bytes_sent_total{{{srv_sel}}}[5m]) * 8)', "legendFormat": "{{site_name}} / {{hostname}} - {{nic}} 发送", "refId": "B"}
        ], 0, 20, 12, 8, unit="bps", color_overrides=[
            timeseries_color_override("byRegexp", ".*接收.*", INBOUND_COLOR),
            timeseries_color_override("byRegexp", ".*发送.*", OUTBOUND_COLOR),
        ]),
        table_panel(
            10, "系统关键服务运行状态",
            f'windows_service_state{{{srv_sel},state="running",name=~"$key_services"}} == 1',
            0, 28, 24, 8, unit="none",
            transformations=clean_organize_transformation("服务状态", {"name": "服务名"})
        ),
        table_panel(
            11, "非运行关键服务",
            f'windows_service_state{{{srv_sel},state!="running",name=~"$key_services"}} == 1',
            12, 20, 12, 8, unit="none",
            transformations=clean_organize_transformation("服务状态", {"name": "服务名", "state": "服务状态"})
        )
    ]

    panels = insert_section_rows(panels, [
        ("Windows 主机概览", 0),
        ("CPU 与内存", 4),
        ("磁盘与系统进程", 12),
        ("网络与非运行关键服务", 20),
        ("关键服务运行清单", 28),
    ])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "server", "windows", "metrics"],
        "templating": {
            "list": [
                make_query_variable(
                    "site", "站点",
                    'query_result(count by (site_name) (up{job="windows_servers"}))',
                    regex='/.*site_name="([^"]+)".*/',
                ),
                make_query_variable(
                    "device", "服务器",
                    'query_result(count by (hostname) (up{job="windows_servers",site_name=~"$site"}))',
                    regex='/.*hostname="([^"]+)".*/',
                ),
                make_windows_key_services_variable(),
            ]
        },
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "browser",
        "title": "08 Windows 服务器监控",
        "uid": "nexora-windows-metrics",
        "version": DASHBOARD_VERSION
    }


# 10. Monitoring Platform Health Dashboard
def build_platform_health_dashboard():
    platform_selector = (
        'job=~"platform_api|platform_hardware_inventory|platform_victoriametrics|platform_vmagent|'
        'platform_snmp_exporter|platform_grafana|platform_cadvisor|platform_postgres_exporter"'
    )
    platform_up = f"up{{{platform_selector}}}"
    up_value_mappings = [
        {
            "type": "value",
            "options": {
                "1": {"text": "UP", "color": HEALTHY_COLOR},
                "0": {"text": "DOWN", "color": CRITICAL_COLOR},
            },
        },
        {
            "type": "special",
            "options": {
                "match": "null",
                "result": {"text": NO_VALUE_TEXT, "color": UNKNOWN_COLOR},
            },
        },
    ]
    metric_source_value_mappings = [
        {
            "type": "value",
            "options": {
                "1": {"text": "可用", "color": HEALTHY_COLOR},
                "0": {"text": "降级", "color": CRITICAL_COLOR},
            },
        },
        {
            "type": "special",
            "options": {
                "match": "null",
                "result": {"text": NO_VALUE_TEXT, "color": UNKNOWN_COLOR},
            },
        },
    ]
    metric_source_last_success_mappings = [
        {
            "type": "value",
            "options": {
                "0": {"text": "尚未成功", "color": NEUTRAL_COLOR},
            },
        }
    ]
    panels = [
        multi_value_stat(
            stat_panel(
                1,
                "平台指标端点（在线 / 失败 / 总数）",
                f"count({platform_up} == 1)",
                0,
                0,
                12,
                4,
                unit="none",
            ),
            [
                ("在线", f"count({platform_up} == 1)"),
                ("失败", f"sum({platform_up} == bool 0)"),
                ("总数", f"count({platform_up})"),
            ],
        ),
        stat_panel(
            4,
            "最大采集耗时",
            f"max(scrape_duration_seconds{{{platform_selector}}})",
            12,
            0,
            4,
            4,
            unit="s",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": WARNING_COLOR, "value": 2},
                {"color": CRITICAL_COLOR, "value": 5},
            ],
        ),
        stat_panel(
            5,
            "监控数据库连接",
            "nexora_monitoring_database_available",
            16,
            0,
            4,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 0},
                {"color": HEALTHY_COLOR, "value": 1},
            ],
            description="1 表示连接与查询成功，0 表示失败。",
        ),
        stat_panel(
            6,
            "平均采集耗时",
            f"avg(scrape_duration_seconds{{{platform_selector}}})",
            20,
            0,
            4,
            4,
            unit="s",
        ),
        timeseries_panel(
            7,
            "平台指标端点状态趋势",
            [
                {
                    "expr": f"max by (job) ({platform_up})",
                    "legendFormat": "{{job}}",
                    "refId": "A",
                }
            ],
            0,
            4,
            12,
            8,
            unit="none",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
            description="1 表示可达，0 表示不可达。",
            line_interpolation="stepAfter",
        ),
        timeseries_panel(
            8,
            "平台指标端点采集耗时趋势",
            [
                {
                    "expr": f"scrape_duration_seconds{{{platform_selector}}}",
                    "legendFormat": "{{job}}",
                    "refId": "A",
                }
            ],
            12,
            4,
            12,
            8,
            unit="s",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
        ),
        table_panel(
            9,
            "平台指标端点状态",
            platform_up,
            0,
            12,
            24,
            8,
            value_col_name="状态",
            value_mappings=up_value_mappings,
            color_mapped_cells=True,
            mapped_cell_mode="color-background",
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {"Time": True, "__name__": True},
                        "indexByName": {"job": 0, "instance": 1, "Value": 2},
                        "renameByName": {
                            "job": "采集作业",
                            "instance": "目标",
                            "Value": "状态",
                        },
                    },
                }
            ],
            description="只反映监控指标端点状态，不代表容器健康。",
        ),
        stat_panel(
            10,
            "vmagent 远程写入积压",
            "sum(vmagent_remotewrite_pending_data_bytes)",
            0,
            20,
            4,
            4,
            unit="bytes",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": WARNING_COLOR, "value": 104857600},
                {"color": CRITICAL_COLOR, "value": 1073741824},
            ],
            description="显示等待写入的数据量；无数据时状态未知。",
        ),
        stat_panel(
            11,
            "5 分钟远程写入推送失败",
            "sum(increase(vmagent_remotewrite_push_failures_total[5m]))",
            4,
            20,
            4,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
        ),
        stat_panel(
            12,
            "5 分钟远程写入丢弃数据块",
            "sum(increase(vmagent_remotewrite_packets_dropped_total[5m]))",
            8,
            20,
            4,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
        ),
        multi_value_stat(
            stat_panel(
                13,
                "VictoriaMetrics 存储（可用 / 已用）",
                'sum(vm_free_disk_space_bytes{job="platform_victoriametrics"})',
                12,
                20,
                8,
                4,
                unit="bytes",
            ),
            [
                ("可用空间", 'sum(vm_free_disk_space_bytes{job="platform_victoriametrics"})'),
                ("已用数据", 'sum(vm_data_size_bytes{job="platform_victoriametrics"})'),
            ],
        ),
        stat_panel(
            15,
            "VictoriaMetrics 只读状态（0可写，1只读）",
            "max(vm_storage_is_read_only)",
            20,
            20,
            4,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
            description="0 表示可写，1 表示只读；无数据时状态未知。",
        ),
        timeseries_panel(
            16,
            "容器 CPU 使用率（单核 = 100%）",
            [{
                "expr": 'sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[5m])) * 100',
                "legendFormat": "{{name}}",
                "refId": "A",
            }],
            0,
            24,
            12,
            8,
            unit="percent",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
            description=None,
        ),
        timeseries_panel(
            17,
            "容器内存工作集",
            [{
                "expr": 'sum by (name) (container_memory_working_set_bytes{name!=""})',
                "legendFormat": "{{name}}",
                "refId": "A",
            }],
            12,
            24,
            12,
            8,
            unit="bytes",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
        timeseries_panel(
            18,
            "容器磁盘读写速率",
            [
                {
                    "expr": 'sum by (name) (rate(container_fs_reads_bytes_total{name!=""}[5m]))',
                    "legendFormat": "{{name}} 读取",
                    "refId": "A",
                },
                {
                    "expr": 'sum by (name) (rate(container_fs_writes_bytes_total{name!=""}[5m]))',
                    "legendFormat": "{{name}} 写入",
                    "refId": "B",
                },
            ],
            0,
            32,
            24,
            8,
            unit="Bps",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
        stat_panel(
            19,
            "Docker 容器采集观测数",
            'count(count by (name) (container_last_seen{name!=""}))',
            0,
            40,
            4,
            4,
            unit="none",
            description="统计已观测到的容器，不代表容器健康。",
        ),
        table_panel(
            20,
            "Docker 容器采集观测清单",
            'max by (name) (container_last_seen{name!=""}) * 1000',
            4,
            40,
            20,
            8,
            unit="dateTimeAsIso",
            value_col_name="最后观测时间",
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {
                            "Time": True,
                            "__name__": True,
                            "id": True,
                            "instance": True,
                            "job": True,
                        },
                        "indexByName": {"name": 0, "Value": 1},
                        "renameByName": {
                            "name": "容器名称",
                            "Value": "最后观测时间",
                        },
                    },
                }
            ],
            description="最后观测时间不代表容器健康状态。",
        ),
        table_panel(
            21,
            "应用指标域 SQL 查询状态",
            "nexora_metrics_source_up",
            0,
            48,
            24,
            8,
            value_col_name="状态",
            value_mappings=metric_source_value_mappings,
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {"Time": True, "__name__": True},
                        "indexByName": {"source": 0, "Value": 1},
                        "renameByName": {"source": "指标域", "Value": "状态"},
                    },
                }
            ],
            description="区分数据库连接成功与各业务指标域查询成功；0 表示该域有 SQL 查询失败。",
        ),
        table_panel(
            22,
            "应用指标域错误分类",
            "nexora_metrics_source_error",
            0,
            56,
            8,
            8,
            value_col_name="错误",
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {"Time": True, "__name__": True},
                        "indexByName": {"source": 0, "category": 1, "Value": 2},
                        "renameByName": {
                            "source": "指标域",
                            "category": "错误分类",
                            "Value": "错误",
                        },
                    },
                }
            ],
            description="只显示有限分类，不输出 SQL 文本或异常详情。无行表示当前没有报告查询错误。",
        ),
        table_panel(
            23,
            "应用指标域最近成功时间",
            "nexora_metrics_source_last_success_timestamp_seconds * 1000",
            8,
            56,
            16,
            8,
            unit="dateTimeAsIso",
            value_col_name="最近成功时间",
            value_mappings=metric_source_last_success_mappings,
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {"Time": True, "__name__": True},
                        "indexByName": {"source": 0, "Value": 1},
                        "renameByName": {
                            "source": "指标域",
                            "Value": "最近成功时间",
                        },
                    },
                }
            ],
            description="进程启动后尚未成功查询的来源返回 0 时间戳。",
        ),
        timeseries_panel(
            24,
            "应用指标域 SQL 查询覆盖率",
            [
                {
                    "expr": "nexora_metrics_source_query_coverage_ratio",
                    "legendFormat": "{{source}}",
                    "refId": "A",
                }
            ],
            0,
            64,
            12,
            8,
            unit="percentunit",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "min"],
            description="成功执行的 SQL 投影占比，不代表源表行级数据完整性。",
        ),
        timeseries_panel(
            25,
            "应用指标域投影耗时",
            [
                {
                    "expr": "nexora_metrics_source_duration_seconds",
                    "legendFormat": "{{source}}",
                    "refId": "A",
                }
            ],
            12,
            64,
            12,
            8,
            unit="s",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
    ]
    panels = insert_section_rows(panels, [
        ("监控端点概况", 0),
        ("采集端点趋势与异常", 4),
        ("存储与远程写入", 20),
        ("容器资源与观测", 40),
        ("应用指标源健康", 48),
        ("应用指标源质量", 56),
        ("应用指标源查询指标", 64),
    ])
    panels = normalize_summary_cards(panels)
    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "monitoring", "platform", "health"],
        "templating": {"list": []},
        "time": {"from": "now-1h", "to": "now"},
        "timezone": "browser",
        "title": "10 监控平台健康",
        "description": "覆盖平台服务可用性、remote-write 队列、VictoriaMetrics 存储和应用容器资源。数据库连接来自 API SELECT 1；Docker API 仅通过内网只读代理供 cAdvisor 获取容器元数据，cAdvisor 仅只读访问宿主 /sys cgroup，不挂载宿主根目录。",
        "uid": "nexora-platform-health",
        "version": DASHBOARD_VERSION,
    }


# PostgreSQL Database Performance Dashboard
def build_postgres_performance_dashboard():
    exporter_job = 'job="platform_postgres_exporter"'
    statement_selector = (
        f'{exporter_job},datname=~"$datname",user=~"$db_user"'
    )
    database_selector = f'{exporter_job},datname=~"$datname"'
    calls_rate = f'sum(rate(pg_stat_statements_calls_total{{{statement_selector}}}[5m]))'
    execution_time_rate = (
        f'sum(rate(pg_stat_statements_seconds_total{{{statement_selector}}}[5m]))'
    )
    average_latency_ms = (
        '1000 * '
        f'({execution_time_rate}) / '
        f'({calls_rate} > 0)'
    )
    rows_rate = f'sum(rate(pg_stat_statements_rows_total{{{statement_selector}}}[5m]))'
    cache_hits = (
        f'sum(rate(pg_stat_database_blks_hit{{{database_selector}}}[5m]))'
    )
    cache_reads = (
        f'sum(rate(pg_stat_database_blks_read{{{database_selector}}}[5m]))'
    )
    cache_hit_percent = f'100 * ({cache_hits}) / (({cache_hits} + {cache_reads}) > 0)'
    collector_success = (
        f'min(pg_scrape_collector_success{{{exporter_job},collector="stat_statements"}})'
    )
    statement_group = 'datname, user, queryid'
    execution_time_rate_by_statement = (
        f'sum by ({statement_group}) '
        f'(rate(pg_stat_statements_seconds_total{{{statement_selector}}}[5m]))'
    )
    calls_rate_by_statement = (
        f'sum by ({statement_group}) '
        f'(rate(pg_stat_statements_calls_total{{{statement_selector}}}[5m]))'
    )
    top_execution_time = f'topk(10, {execution_time_rate_by_statement})'
    top_average_latency = (
        'topk(10, '
        f'(1000 * {execution_time_rate_by_statement} / {calls_rate_by_statement}) '
        f'and on({statement_group}) ({calls_rate_by_statement} > 0))'
    )
    table_columns = {
        "Time": True,
        "__name__": True,
        "job": True,
        "instance": True,
    }
    def top_table_transformations(value_name):
        return [{
            "id": "organize",
            "options": {
                "excludeByName": table_columns,
                "indexByName": {"datname": 0, "user": 1, "queryid": 2, "Value": 3},
                "renameByName": {
                    "datname": "数据库",
                    "user": "数据库用户",
                    "queryid": "查询 ID",
                    "Value": value_name,
                },
            },
        }]
    health_mappings = [
        {
            "type": "value",
            "options": {
                "1": {"text": "正常", "color": HEALTHY_COLOR},
                "0": {"text": "失败", "color": CRITICAL_COLOR},
            },
        }
    ]
    panels = [
        row_panel(900, "采集健康与性能概览", 0),
        stat_panel(
            1,
            "数据库采集器抓取状态",
            f'min(up{{{exporter_job}}})',
            0,
            1,
            unit="none",
            color=HEALTHY_COLOR,
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 0},
                {"color": HEALTHY_COLOR, "value": 1},
            ],
            value_mappings=health_mappings,
            description="1 表示 exporter 可抓取，0 表示抓取失败；无样本表示采集状态未知。",
        ),
        stat_panel(
            2,
            "语句统计采集状态",
            collector_success,
            4,
            1,
            unit="none",
            color=HEALTHY_COLOR,
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 0},
                {"color": HEALTHY_COLOR, "value": 1},
            ],
            value_mappings=health_mappings,
            description="取 exporter 对 stat_statements collector 的抓取状态；无样本表示未知。",
        ),
        stat_panel(
            3,
            "SQL 调用速率",
            calls_rate,
            8,
            1,
            unit="short",
            color=INFO_COLOR,
            description="所选数据库和用户的调用速率，按 5 分钟窗口计算。",
        ),
        stat_panel(
            4,
            "执行耗时速率（秒执行时间 / 秒）",
            execution_time_rate,
            12,
            1,
            unit="short",
            color=INFO_COLOR,
            description=(
                "pg_stat_statements 累计执行秒数的 5 分钟速率；并发执行时该值可以大于 1。"
            ),
        ),
        stat_panel(
            5,
            "平均单次执行耗时",
            average_latency_ms,
            16,
            1,
            unit="ms",
            color=INFO_COLOR,
            description="累计执行耗时速率除以调用速率，得到按调用数加权的平均毫秒数。",
        ),
        stat_panel(
            6,
            "行读写速率",
            rows_rate,
            20,
            1,
            unit="short",
            color=INFO_COLOR,
            description="SQL 返回或影响的行数速率；它不表示扫描行数。",
        ),
        stat_panel(
            7,
            "数据库共享缓冲区命中率",
            cache_hit_percent,
            0,
            5,
            w=6,
            unit="percent",
            color=INFO_COLOR,
            description="按所选数据库统计 shared buffer 命中率；该指标不属于单条 SQL。",
        ),
        row_panel(901, "整体性能趋势", 10),
        timeseries_panel(
            8,
            "SQL 调用速率趋势",
            [{
                "expr": calls_rate,
                "legendFormat": "每秒调用次数",
                "refId": "A",
            }],
            0,
            11,
            12,
            8,
            unit="short",
            color_overrides=[timeseries_color_override("byName", "每秒调用次数", INFO_COLOR)],
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
        timeseries_panel(
            9,
            "SQL 执行耗时速率趋势",
            [{
                "expr": execution_time_rate,
                "legendFormat": "每秒执行耗时（秒）",
                "refId": "A",
            }],
            12,
            11,
            12,
            8,
            unit="short",
            color_overrides=[
                timeseries_color_override(
                    "byName", "每秒执行耗时（秒）", INFO_COLOR
                )
            ],
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
        row_panel(902, "热点 SQL（按查询 ID 汇总，不读取 SQL 文本）", 20),
        table_panel(
            10,
            "执行耗时速率 Top 10",
            top_execution_time,
            0,
            21,
            12,
            8,
            value_col_name="执行耗时速率（秒 / 秒）",
            transformations=top_table_transformations("执行耗时速率（秒 / 秒）"),
            description="按数据库、用户和 查询 ID 汇总 Top 10，不读取 SQL 文本。",
        ),
        table_panel(
            11,
            "平均单次执行耗时 Top 10",
            top_average_latency,
            12,
            21,
            12,
            8,
            unit="ms",
            value_col_name="平均执行耗时（毫秒）",
            transformations=top_table_transformations("平均执行耗时（毫秒）"),
            description=(
                "最多显示 10 个 查询 ID，按每次调用的加权平均执行时间排序。"
            ),
        ),
        row_panel(903, "统计重置说明", 30),
        {
            "id": 12,
            "title": "语句统计计数器说明",
            "type": "text",
            "gridPos": {"h": 4, "w": 24, "x": 0, "y": 31},
            "options": {
                "mode": "markdown",
                "content": (
                    "面板使用 `rate()` 计算 5 分钟速率，Prometheus 会处理可观测到的计数器下降。\n\n"
                    "执行 `pg_stat_statements_reset()` 等统计重置会重置累计值；"
                    "postgres_exporter v0.20.1 的 stat_statements 指标不包含该扩展的重置时间，"
                    "因此本页无法显示具体重置时点。"
                ),
            },
        },
    ]
    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "postgresql", "database", "performance"],
        "templating": {
            "list": [
                make_query_variable(
                    "datname",
                    "数据库",
                    f'label_values(pg_stat_statements_calls_total{{{exporter_job}}}, datname)',
                ),
                make_query_variable(
                    "db_user",
                    "数据库用户",
                    f'label_values(pg_stat_statements_calls_total{{{exporter_job},datname=~"$datname"}}, user)',
                ),
            ]
        },
        "time": {"from": "now-1h", "to": "now"},
        "timezone": "browser",
        "title": "13 PostgreSQL 数据库性能",
        "description": (
            "展示 postgres_exporter 的 pg_stat_statements counters 与数据库级 shared buffer 命中率。"
            "Top SQL 按 查询 ID 识别，不使用或展示 SQL 文本。"
        ),
        "uid": "nexora-postgres-performance",
        "version": DASHBOARD_VERSION,
    }


# 11. Internet Probe Quality Dashboard
def _wan_legacy_panel_catalog():
    samples_1h = 'nexora_outbound_probe_samples{window="1h"}'
    availability_1h = 'nexora_outbound_probe_availability_ratio{window="1h"}'
    latency_avg_1h = 'nexora_outbound_probe_latency_avg_ms_by_type{window="1h",probe_type="icmp_ping"}'
    latency_max_1h = 'nexora_outbound_probe_latency_max_ms_by_type{window="1h",probe_type="icmp_ping"}'
    samples_24h = 'nexora_outbound_probe_samples{window="24h"}'
    availability_24h = 'nexora_outbound_probe_availability_ratio{window="24h"}'
    latency_avg_24h = 'nexora_outbound_probe_latency_avg_ms_by_type{window="24h",probe_type="icmp_ping"}'
    latency_max_24h = 'nexora_outbound_probe_latency_max_ms_by_type{window="24h",probe_type="icmp_ping"}'
    panels = [
        stat_panel(
            1,
            "1h 拨测样本",
            samples_1h,
            0,
            0,
            6,
            4,
            unit="none",
        ),
        stat_panel(
            2,
            "1h 系统级拨测可用率",
            availability_1h,
            6,
            0,
            6,
            4,
            unit="percentunit",
        ),
        stat_panel(
            3,
            "1h ICMP 平均 RTT",
            latency_avg_1h,
            12,
            0,
            6,
            4,
            unit="ms",
        ),
        stat_panel(
            4,
            "1h ICMP 最大 RTT",
            latency_max_1h,
            18,
            0,
            6,
            4,
            unit="ms",
        ),
        stat_panel(
            5,
            "24h 拨测样本",
            samples_24h,
            0,
            4,
            6,
            4,
            unit="none",
        ),
        stat_panel(
            6,
            "24h 系统级拨测可用率",
            availability_24h,
            6,
            4,
            6,
            4,
            unit="percentunit",
        ),
        stat_panel(
            7,
            "24h ICMP 平均 RTT",
            latency_avg_24h,
            12,
            4,
            6,
            4,
            unit="ms",
        ),
        stat_panel(
            8,
            "24h ICMP 最大 RTT",
            latency_max_24h,
            18,
            4,
            6,
            4,
            unit="ms",
        ),
        timeseries_panel(
            9,
            "系统级拨测可用率趋势（滚动窗口）",
            [
                {
                    "expr": availability_1h,
                    "legendFormat": "1h 可用率",
                    "refId": "A",
                },
                {
                    "expr": availability_24h,
                    "legendFormat": "24h 可用率",
                    "refId": "B",
                },
            ],
            0,
            8,
            12,
            8,
            unit="percentunit",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
        ),
        timeseries_panel(
            10,
            "ICMP RTT 趋势（滚动窗口）",
            [
                {
                    "expr": latency_avg_1h,
                    "legendFormat": "1h 平均 RTT",
                    "refId": "A",
                },
                {
                    "expr": latency_max_1h,
                    "legendFormat": "1h 最大 RTT",
                    "refId": "B",
                },
                {
                    "expr": latency_avg_24h,
                    "legendFormat": "24h 平均 RTT",
                    "refId": "C",
                },
                {
                    "expr": latency_max_24h,
                    "legendFormat": "24h 最大 RTT",
                    "refId": "D",
                },
            ],
            12,
            8,
            12,
            8,
            unit="ms",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
        ),
        timeseries_panel(
            11,
            "各协议拨测成功率（24h）",
            [{
                "expr": 'nexora_outbound_probe_success_ratio_by_type{window="24h"}',
                "legendFormat": "{{probe_type}}",
                "refId": "A",
            }],
            0,
            16,
            12,
            8,
            unit="percentunit",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull"],
            description=None,
        ),
        timeseries_panel(
            12,
            "各协议平均响应时间（24h）",
            [{
                "expr": 'nexora_outbound_probe_latency_avg_ms_by_type{window="24h"}',
                "legendFormat": "{{probe_type}}",
                "refId": "A",
            }],
            12,
            16,
            12,
            8,
            unit="ms",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
            description="ICMP 为往返时延；其他协议为自身响应时间。",
        ),
        stat_panel(
            13,
            "24h ICMP 多回显丢包率",
            'nexora_outbound_probe_icmp_packet_loss_ratio{window="24h"}',
            0,
            24,
            6,
            4,
            unit="percentunit",
            description=None,
        ),
        stat_panel(
            14,
            "24h ICMP 包间时延变化",
            'nexora_outbound_probe_icmp_jitter_avg_ms{window="24h"}',
            6,
            24,
            6,
            4,
            unit="ms",
            description=None,
        ),
        stat_panel(
            15,
            "1h WAN 接口采集成功率",
            'nexora_wan_interface_collection_success_ratio{window="1h"}',
            12,
            24,
            6,
            4,
            unit="percentunit",
            description="仅统计已启用的 WAN 接口。",
        ),
        stat_panel(
            16,
            "24h WAN 接口 Oper UP 比例",
            'nexora_wan_interface_oper_up_ratio{window="24h"}',
            18,
            24,
            6,
            4,
            unit="percentunit",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 0},
                {"color": WARNING_COLOR, "value": 0.95},
                {"color": HEALTHY_COLOR, "value": 0.99},
            ],
            description="只按采集成功样本计算，不代表端到端 SLA。",
        ),
        timeseries_panel(
            17,
            "当前 WAN 接口健康状态",
            [{
                "expr": 'nexora_wan_circuit_health',
                "legendFormat": "{{status}}",
                "refId": "A",
            }],
            0,
            28,
            12,
            8,
            unit="short",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull"],
        ),
        timeseries_panel(
            18,
            "WAN 接口平均上下行流量（24h 滚动）",
            [
                {
                    "expr": 'nexora_wan_interface_avg_download_bps{window="24h"}',
                    "legendFormat": "下行",
                    "refId": "A",
                },
                {
                    "expr": 'nexora_wan_interface_avg_upload_bps{window="24h"}',
                    "legendFormat": "上行",
                    "refId": "B",
                },
            ],
            12,
            28,
            12,
            8,
            unit="bps",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
            color_overrides=[
                timeseries_color_override("byName", "下行", INBOUND_COLOR),
                timeseries_color_override("byName", "上行", OUTBOUND_COLOR),
            ],
            description="显示启用接口的平均速率，不是线路总流量。",
        ),
        timeseries_panel(
            19,
            "WAN 接口错误与丢弃（24h 累计）",
            [
                {
                    "expr": 'nexora_wan_interface_errors_total{window="24h"}',
                    "legendFormat": "错误",
                    "refId": "A",
                },
                {
                    "expr": 'nexora_wan_interface_discards_total{window="24h"}',
                    "legendFormat": "丢弃",
                    "refId": "B",
                },
            ],
            0,
            36,
            24,
            8,
            unit="short",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull"],
            color_overrides=[
                timeseries_color_override("byName", "错误", ERROR_COLOR),
                timeseries_color_override("byName", "丢弃", DISCARD_COLOR),
            ],
        ),
        stat_panel(
            20,
            "当前连续 DOWN 的 WAN 接口",
            "nexora_wan_interface_active_down_links",
            0,
            44,
            8,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
            description="仅统计采集正常、管理启用且运行 Down 的线路。",
        ),
        stat_panel(
            21,
            "连续 DOWN 时长估算（最长）",
            "nexora_wan_interface_continuous_down_estimate_max_seconds",
            8,
            44,
            8,
            4,
            unit="s",
            description="按采样结果估算，实际故障起点可能不同。",
        ),
        stat_panel(
            22,
            "当前零流量告警专线数",
            "nexora_wan_zero_traffic_alert_links",
            16,
            44,
            8,
            4,
            unit="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": CRITICAL_COLOR, "value": 1},
            ],
            description="有效专用接口样本中，上下行速率同时为 0 即触发。此处为系统汇总数；专线告警明细在 Nexora 专线中心的告警事件页查看。",
        ),
    ]

    for panel in panels:
        grid = panel.get("gridPos") or {}
        if panel.get("id") in {20, 21, 22}:
            grid["y"] = 8
        elif int(grid.get("y", -1)) >= 8:
            grid["y"] = int(grid["y"]) + 4

    panels = insert_section_rows(panels, [
        ("1h / 24h 拨测概览", 0),
        ("当前 WAN 接口故障与零流量告警", 8),
        ("拨测质量趋势", 12),
        ("WAN 接口健康与流量", 28),
    ])
    panels = normalize_summary_cards(panels)
    return panels


def build_outbound_probe_quality_dashboard():
    panels = []
    for panel in _wan_legacy_panel_catalog():
        if panel["id"] <= 14 or panel["title"] in {"1h / 24h 拨测概览", "拨测质量趋势"}:
            position = panel["gridPos"]
            panels.append({**panel, "gridPos": {**position, "y": position["y"] - (4 if position["y"] >= 12 else 0)}})
    return {
        "annotations": {"list": []}, "editable": False, "id": None, "links": [],
        "panels": panels, "refresh": "1m", "schemaVersion": 39,
        "tags": ["nexora", "monitoring", "outbound", "probe"],
        "templating": {"list": []}, "time": {"from": "now-24h", "to": "now"}, "timezone": "browser",
        "title": "11 WAN 链路健康与拨测质量",
        "description": "系统级出向探测概览，覆盖 ICMP、TCP、DNS 和 HTTP。",
        "uid": "nexora-outbound-probe-quality", "version": WAN_DASHBOARD_VERSION,
    }


WAN_CIRCUIT_CATALOG = "nexora_wan_circuit_catalog_timestamp_seconds"
WAN_CIRCUIT_FILTER = (
    'site_name=~"$site",provider=~"$provider",service_type=~"$service_type",'
    'link_role=~"$link_role",health=~"$health",circuit_label=~"(?i).*${keyword:regex}.*"'
)
# Detail panels are empty until a circuit is picked; say so instead of a bare "no data".
WAN_CIRCUIT_NO_VALUE = "未选线路或暂无采样"


def wan_circuit_filter_variables():
    """Cascading search filters built from the circuit catalog's current labels."""
    upstream = ['circuit_id!="__unset__"']
    variables = []
    for name, label_name, label, description in (
        ("site", "site_name", "站点", "按站点筛选线路。"),
        ("provider", "provider", "运营商", "按运营商筛选线路。"),
        ("service_type", "service_type", "服务类型", "按服务类型筛选线路。"),
        ("link_role", "link_role", "线路角色", "按主用、备用等线路角色筛选。"),
        ("health", "health", "健康状态", "按当前健康状态筛选；查看历史时间段时仍按现在的状态。"),
    ):
        selector = ",".join(upstream)
        variable = make_query_variable(
            name, label,
            f'query_result(count by ({label_name}) ((time() - {WAN_CIRCUIT_CATALOG}{{{selector}}}) < 150))',
            regex=f'/{label_name}="([^"]*)"/',
        )
        variable.update(datasource={"type": "prometheus", "uid": DS_UID}, sort=1, hide=0, refresh=2,
                        description=description)
        variables.append(variable)
        upstream.append(f'{label_name}=~"${name}"')
    variables.append({
        "name": "keyword", "label": "关键字", "type": "textbox", "hide": 0, "query": "",
        "current": {"text": "", "value": ""}, "options": [],
        "description": "匹配线路名称、站点或线路编号，不区分大小写。",
    })
    return variables


def wan_circuit_overview_field_config():
    port_state = [{"type": "value", "options": {
        "0": {"text": "DOWN", "color": CRITICAL_COLOR},
        "1": {"text": "UP", "color": HEALTHY_COLOR},
    }}]
    health = [{"type": "value", "options": {
        "正常": {"text": "正常", "color": HEALTHY_COLOR},
        "不可用": {"text": "不可用", "color": CRITICAL_COLOR},
        "未知": {"text": "未知", "color": NEUTRAL_COLOR},
        "已停用": {"text": "已停用", "color": NEUTRAL_COLOR},
    }}]
    color_text = {"id": "custom.cellOptions", "value": {"type": "color-text"}}
    open_circuit = {"id": "links", "value": [{
        "title": "查看这条线路",
        "url": "/d/nexora-wan-circuits/nexora-wan-circuits?var-circuit=${__data.fields[\"circuit_id\"]}"
               "&${site:queryparam}&${provider:queryparam}&${service_type:queryparam}"
               "&${link_role:queryparam}&${health:queryparam}&${keyword:queryparam}&from=${__from}&to=${__to}",
        "targetBlank": False,
    }]}

    def column(name, *properties):
        return {"matcher": {"id": "byName", "options": name}, "properties": list(properties)}

    return {
        "defaults": {
            "unit": "none", "noValue": "没有符合筛选条件的线路",
            "color": {"mode": "thresholds"}, "custom": {"filterable": True},
        },
        "overrides": [
            column("circuit_id", {"id": "custom.hidden", "value": True}),
            column("线路", open_circuit),
            column("健康状态", {"id": "mappings", "value": health}, color_text),
            column("A 端状态", {"id": "mappings", "value": port_state}, color_text),
            column("Z 端状态", {"id": "mappings", "value": port_state}, color_text),
            column("A 端入向", {"id": "unit", "value": "bps"}),
            column("A 端出向", {"id": "unit", "value": "bps"}),
            column("合同带宽利用率", {"id": "unit", "value": "percent"}),
            column("往返时延", {"id": "unit", "value": "ms"}),
            column("采样距今", {"id": "unit", "value": "s"}),
        ],
    }


def wan_circuit_overview_panel():
    """One row per circuit matching the filters, so the page is useful before a circuit is picked."""
    catalog = f'(0 * ((time() - {WAN_CIRCUIT_CATALOG}{{circuit_id!="__unset__",{WAN_CIRCUIT_FILTER}}}) < 150) + 1)'

    def binding(side=None):
        matcher = f'{{side="{side}"}}' if side else ""
        return f"(0 * ((time() - nexora_wan_circuit_binding_timestamp_seconds{matcher}) < 150) + 1)"

    def by_circuit(port_metric, side=None, agg="max"):
        # Port metrics carry no circuit; a shared port is bound to several circuits, so the
        # binding is the "many" side of the join.
        return (f"{agg} by (circuit_id) ({port_metric} * on (tenant_id,asset_id,interface_id,ifIndex) "
                f"group_right() {binding(side)}) and on (circuit_id) {catalog}")

    queries = (
        ("A", catalog),
        ("B", by_circuit("nexora_wan_endpoint_port_up", "A", "min")),
        ("C", by_circuit("nexora_wan_endpoint_port_up", "Z", "min")),
        ("D", by_circuit('nexora_wan_endpoint_port_bps{direction="in"}', "A")),
        ("E", by_circuit('nexora_wan_endpoint_port_bps{direction="out"}', "A")),
        ("F", by_circuit("max by (tenant_id,asset_id,interface_id,ifIndex) "
                         "(nexora_wan_endpoint_contract_utilization_percent)", "A")),
        ("G", f"max by (circuit_id) (nexora_wan_circuit_probe_rtt_ms) and on (circuit_id) {catalog}"),
        ("H", f"time() - {by_circuit('nexora_wan_endpoint_last_sample_timestamp_seconds', agg='min')}"),
    )
    renames = {
        "circuit_label": "线路", "health": "健康状态",
        "a_device": "A 端设备", "a_interface": "A 端接口", "Value #B": "A 端状态",
        "z_device": "Z 端设备", "z_interface": "Z 端接口", "Value #C": "Z 端状态",
        "Value #D": "A 端入向", "Value #E": "A 端出向", "Value #F": "合同带宽利用率", "Value #G": "往返时延",
        "Value #H": "采样距今", "site_name": "站点", "provider": "运营商", "service_type": "服务类型",
        "link_role": "线路角色",
    }
    order = list(renames) + ["circuit_id"]
    excludes = {name: True for name in ["Time", "job", "instance", "__name__", "Value #A"]
                + [f"Time {index}" for index in range(1, len(queries) + 1)]}
    panel = table_panel(
        44, "线路总览", "", 0, 0, 24, 9,
        targets=[{"expr": expr, "format": "table", "instant": True, "refId": ref} for ref, expr in queries],
        transformations=[
            {"id": "joinByField", "options": {"byField": "circuit_id", "mode": "outer"}},
            {"id": "organize", "options": {
                "excludeByName": excludes,
                "indexByName": {name: index for index, name in enumerate(order)},
                "renameByName": renames,
            }},
        ],
        description="符合筛选条件的全部线路及两端设备、接口和状态。点线路名称查看曲线；未纳管的一端显示运营商侧。",
    )
    panel["fieldConfig"] = wan_circuit_overview_field_config()
    panel["options"]["sortBy"] = [{"displayName": "A 端状态", "desc": False}]
    return panel


def build_wan_circuits_dashboard():
    def circuit_endpoint(metric, side, matcher="", historical=False):
        selector = f"{metric}{{{matcher}}}" if matcher else metric
        binding_metric = f'nexora_wan_circuit_binding_timestamp_seconds{{circuit_id=${{circuit:doublequote}},side="{side}"}}'
        # group_left brings the bound device and interface names onto the port series,
        # so every panel says which device and port it is showing.
        join = "* on (tenant_id,asset_id,interface_id,ifIndex) group_left(device_name,interface_name)"
        if historical:
            # Review #67: a history panel joins every point with the binding
            # that was valid at that point, so a port swap does not rewrite
            # the circuit's past with the new port's traffic.
            return f"({selector} {join} (0 * ((time() - {binding_metric}) < 150) + 1))"
        # Current-state panels resolve the binding at the end of the range.
        end_time = "${__to:date:seconds}"
        binding = f"{binding_metric} @ {end_time}"
        return f"({selector} {join} (0 * ({end_time} - {binding} < 150) + 1))"
    port_states = [{"type": "value", "options": {
        "0": {"text": "DOWN", "color": CRITICAL_COLOR},
        "1": {"text": "UP", "color": HEALTHY_COLOR},
    }}]
    panels = [
        stat_panel(38, "A 端接口状态", circuit_endpoint("nexora_wan_endpoint_port_up", "A"),
                   0, 0, 6, 4, value_mappings=port_states, text_mode="value_and_name"),
        stat_panel(39, "Z 端接口状态", circuit_endpoint("nexora_wan_endpoint_port_up", "Z"),
                   6, 0, 6, 4, value_mappings=port_states, text_mode="value_and_name"),
        timeseries_panel(
            37, "专线双向接口流量",
            [
                {"expr": circuit_endpoint("nexora_wan_endpoint_port_bps", side, f'direction="{direction}"', historical=True),
                 "legendFormat": f'{"A → Z" if (side, direction) in (("A", "out"), ("Z", "in")) else "Z → A"}'
                                 f' · {side} 端{label}（{{{{device_name}}}} {{{{interface_name}}}}）',
                 "refId": f"{side}{direction.upper()}"}
                for side in ("A", "Z")
                for direction, label in (("in", "入向"), ("out", "出向"))
            ],
            0, 4, 24, 8, unit="bps",
            description="每个时间点按当时的端口绑定取流量。共享端口显示端口合计流量。",
        ),
    ]
    sample_age = stat_panel(
        43, "A/Z 端最近采样距今", "", 12, 0, 12, 4, unit="s", text_mode="value_and_name",
        description="距离两端接口最近一次采样过去了多久。尚无采样时显示为空。",
    )
    sample_age["targets"] = [
        {"expr": f'time() - {circuit_endpoint("nexora_wan_endpoint_last_sample_timestamp_seconds", side)}',
         "legendFormat": f"{side} 端 · {{{{device_name}}}} · {{{{interface_name}}}}", "refId": side, "instant": True}
        for side in ("A", "Z")
    ]
    panels.insert(2, sample_age)
    for status_panel in panels[:2]:
        status_panel["targets"][0]["legendFormat"] = "{{device_name}} · {{interface_name}}"

    for panel_id, title, fields, x, description in (
        (60, "往返时延与响应时延", (("rtt_ms", "往返时延"), ("latency_ms", "响应时延")), 0,
         "往返时延来自 ICMP 拨测和设备 NQA/IP SLA；响应时延来自 TCP、DNS、HTTP 拨测。"),
        (62, "往返时延抖动", (("jitter_ms", "时延抖动"),), 12,
         "来自这条线路 ICMP 拨测记录的往返时延抖动。设备侧 NQA/IP SLA 目前只导出往返时延。"),
    ):
        panel = timeseries_panel(panel_id, title, [
            {"expr": f'nexora_wan_circuit_probe_{field}{{circuit_id=${{circuit:doublequote}}}}',
             "legendFormat": label + " · {{side}} 端 · 来源 {{source}} · 目标 {{target}}", "refId": field,
             "range": True, "instant": False}
            for field, label in fields
        ], x, 12, 12, 8, unit="ms", description=description)
        panel["fieldConfig"]["defaults"]["custom"]["spanNulls"] = False
        panels.append(panel)
    overview = wan_circuit_overview_panel()
    for panel in panels:
        panel["gridPos"]["y"] += overview["gridPos"]["h"]
    panels.insert(0, overview)
    circuit_variable = make_query_variable(
        "circuit", "搜索线路",
        f'query_result(((time() - {WAN_CIRCUIT_CATALOG}{{circuit_id="__unset__"}}) < 150) or '
        f'((time() - {WAN_CIRCUIT_CATALOG}{{circuit_id!="__unset__",{WAN_CIRCUIT_FILTER}}}) < 150))',
        multi=False, include_all=False, regex=r'/circuit_label="(?<text>[^"]+)|circuit_id="(?<value>[^"]+)/g',
    )
    circuit_variable.update(
        datasource={"type": "prometheus", "uid": DS_UID}, sort=5, hide=0, refresh=2,
        current={"selected": True, "text": "— 选择线路 —", "value": "__unset__"},
        description="在上方筛选结果中选择一条线路，查看下方的接口状态、流量和拨测曲线。也可以直接点总览表里的线路名称。",
    )
    return {
        "annotations": {"list": []}, "editable": False, "id": None, "links": [],
        "panels": panels, "refresh": "1m", "schemaVersion": 39,
        "tags": ["nexora", "wan", "circuits"],
        "templating": {"list": wan_circuit_filter_variables() + [circuit_variable]},
        "time": {"from": "now-24h", "to": "now"}, "timezone": "browser",
        "title": "15 专线监控",
        "description": "先按站点、运营商、服务类型、角色、健康状态或关键字筛选，总览表列出全部符合条件的线路；"
                       "选中一条线路后查看它的接口状态、流量、样本年龄、RTT、响应时延和抖动。",
        "uid": "nexora-wan-circuits", "version": WAN_CIRCUITS_DASHBOARD_VERSION,
    }


def wan_overview_panels(y=0):
    groups = (
        (46, "线路总数与启用数", "inventory", "state"),
        (47, "线路健康状态", "health", "status"),
        (48, "SNMP 有效采样覆盖", "snmp_coverage", "coverage"),
        (49, "监控模式", "mode", "mode"),
        (50, "按运营商", "provider", "provider"),
        (51, "按站点", "site", "site"),
        (52, "按服务类型", "service_type", "service_type"),
        (53, "按线路角色", "role", "role"),
    )
    return [row_panel(906, "WAN 专线总览", y)] + [
        bar_gauge_panel(
            panel_id, title, f"nexora_wan_circuits{'_' if metric == 'inventory' else '_by_'}{metric}"
            if metric not in {"health", "snmp_coverage"} else f"nexora_wan_circuit_{metric}",
            (index % 2) * 12, y + 1 + (index // 2) * 8, unit="short",
            legend_format="{{" + label + "}}", max_value=None, color=NEUTRAL_COLOR, thresholds=[], instant=True,
        )
        for index, (panel_id, title, metric, label) in enumerate(groups)
    ]


def build_scoped_wan_dashboard():
    panels = wan_overview_panels()
    for panel_id, title, field, unit, x in (
        (60, "探测时延", "latency_ms", "ms", 0),
        (61, "探测丢包率", "packet_loss_percent", "percent", 8),
        (62, "探测抖动", "rtt_jitter_ms", "ms", 16),
    ):
        panel = timeseries_panel(panel_id, title, [{
            "expr": f'nexora_wan_probe_{field}{{link_id="${{link_id:raw}}",source="${{probe_source:raw}}",series_id="${{series_id:raw}}"}}',
            "legendFormat": title, "refId": "A", "range": True, "instant": False,
        }], x, 34, 8, 8, unit=unit)
        panel["fieldConfig"]["defaults"]["custom"]["spanNulls"] = False
        panels.append(panel)
    panels.append(table_panel(63, "异常线路与最近告警", "nexora_wan_circuit_recent_alerts", 0, 42, 24, 9,
        transformations=clean_organize_transformation(
            value_col_name="当前告警数", extra_excludes={"Time": True},
            extra_renames={"link_name": "线路", "link_id": "线路 ID", "event_id": "事件 ID", "severity": "级别", "status": "状态", "started_at": "开始时间"},
        ), value_col_name="当前告警数", unit="short",
        description="按当前告警数量和时间排序。每条线路返回一条最近的事件，优先返回当前告警。"))
    source = {"type": "prometheus", "uid": "${DS_WAN_SCOPED}"}
    for panel in panels:
        if panel["type"] != "row":
            panel["datasource"] = source
            for target in panel.get("targets", []):
                target["datasource"] = source
    return {
        "__inputs": [{"name": "DS_WAN_SCOPED", "label": "Nexora WAN (scoped)", "type": "datasource", "pluginId": "prometheus", "pluginName": "Prometheus"}],
        "id": None, "uid": "nexora-wan-scoped-overview", "version": 1, "schemaVersion": 39,
        "title": "WAN 专线总览（授权范围）", "editable": False, "refresh": "1m",
        "panels": panels, "time": {"from": "now-15m", "to": "now"}, "timezone": "browser",
        "tags": ["nexora", "wan"], "templating": {"list": [
            {"name": "link_id", "label": "线路 ID", "type": "textbox", "query": "__unset__", "current": {"text": "__unset__", "value": "__unset__"}},
            {"name": "probe_source", "label": "采集来源", "type": "custom", "query": "probe,nqa", "current": {"text": "probe", "value": "probe"}},
            {"name": "series_id", "label": "探测序列 ID", "type": "textbox", "query": "__unset__", "current": {"text": "__unset__", "value": "__unset__"}},
        ]},
    }


ALERT_DELIVERY_STATUS_ZH = {"queued": "排队中", "sending": "发送中", "retrying": "重试中", "succeeded": "成功", "failed": "失败", "skipped": "已跳过", "unknown": "未知"}
ALERT_OUTBOX_STATUS_ZH = {"pending": "待处理", "processing": "处理中", "succeeded": "成功", "failed": "失败", "unknown": "未知"}
ALERT_CHANNEL_ZH = {"workspace": "站内消息", "feishu": "飞书", "dingtalk": "钉钉", "wechat": "企业微信", "email": "邮件", "global_webhook": "全局回调", "unknown": "未知"}


def with_chinese_label_values(expr, label, names):
    """Show exported English enum values in Chinese without changing the stored series."""
    for value, name in names.items():
        expr = f'label_replace({expr}, "{label}", "{name}", "{label}", "^{value}$")'
    return expr


# 12. Alert Operations & Notification Effectiveness Dashboard
def build_alert_operations_dashboard():
    open_thresholds = [
        {"color": NEUTRAL_COLOR, "value": None},
        {"color": WARNING_COLOR, "value": 1},
        {"color": CRITICAL_COLOR, "value": 5},
    ]
    completed_status_selector = 'nexora_alert_delivery_attempts_24h{status=~"succeeded|retrying|failed"}'
    completed_attempts_expr = f"sum({completed_status_selector})"
    success_rate_expr = (
        f'(((sum(nexora_alert_delivery_attempts_24h{{status="succeeded"}}) / {completed_attempts_expr}) '
        f'and ({completed_attempts_expr} > 0)) or '
        f'(vector(-1) and on() (count({completed_status_selector}) > 0)))'
    )
    panels = [
        stat_panel(
            1,
            "当前打开告警",
            "sum(nexora_alert_open_events)",
            0,
            0,
            12,
            4,
            unit="none",
            thresholds=open_thresholds,
        ),
        stat_panel(
            6,
            "24h 告警成功率",
            success_rate_expr,
            12,
            0,
            12,
            4,
            unit="percentunit",
            description="按已完成的通知尝试计算；无完成记录时显示无数据。",
            value_mappings=NO_COMPLETED_DELIVERY_VALUE_MAPPINGS,
        ),
        timeseries_panel(
            7,
            "近 24 小时告警生命周期",
            [
                {
                    "expr": "nexora_alert_events_created_24h",
                    "legendFormat": "新增告警",
                    "refId": "A",
                },
                {
                    "expr": "nexora_alert_events_acknowledged_24h",
                    "legendFormat": "已确认告警",
                    "refId": "B",
                },
                {
                    "expr": "nexora_alert_events_resolved_24h",
                    "legendFormat": "已恢复告警",
                    "refId": "C",
                },
            ],
            0,
            4,
            12,
            8,
            unit="short",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
            description=None,
        ),
        timeseries_panel(
            8,
            "当前未恢复告警严重度分布",
            [
                {
                    "expr": f'sum(nexora_alert_open_events{{severity="{severity}"}})',
                    "legendFormat": label,
                    "refId": chr(ord("A") + index),
                }
                for index, (severity, label) in enumerate(ALERT_SEVERITY_LABELS)
            ],
            12,
            4,
            12,
            8,
            unit="short",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=[],
            color_overrides=[
                timeseries_color_override(
                    "byRegexp", ".*严重.*", ALERT_SEVERITY_COLORS["critical"]
                ),
                timeseries_color_override(
                    "byRegexp", ".*主要.*", ALERT_SEVERITY_COLORS["major"]
                ),
                timeseries_color_override(
                    "byRegexp", ".*警告.*", ALERT_SEVERITY_COLORS["warning"]
                ),
                timeseries_color_override(
                    "byRegexp", ".*次要.*", ALERT_SEVERITY_COLORS["minor"]
                ),
            ],
            description=None,
        ),
        timeseries_panel(
            9,
            "近 24 小时通知投递结果",
            [
                {
                    "expr": with_chinese_label_values(with_chinese_label_values("sum by (channel, status) (nexora_alert_delivery_attempts_24h)", "status", ALERT_DELIVERY_STATUS_ZH), "channel", ALERT_CHANNEL_ZH),
                    "legendFormat": "{{channel}} / {{status}}",
                    "refId": "A",
                }
            ],
            0,
            12,
            12,
            8,
            unit="short",
            legend_display_mode="table",
            legend_placement="right",
            legend_calcs=["lastNotNull", "max"],
            description=None,
        ),
        timeseries_panel(
            10,
            "通知发件箱当前状态",
            [
                {
                    "expr": with_chinese_label_values("sum by (status) (nexora_alert_outbox_items)", "status", ALERT_OUTBOX_STATUS_ZH),
                    "legendFormat": "{{status}}",
                    "refId": "A",
                }
            ],
            12,
            12,
            12,
            8,
            unit="short",
            legend_display_mode="table",
            legend_placement="right",
            legend_calcs=["lastNotNull", "max"],
            description=None,
        ),
        stat_panel(
            11,
            "当前最久未恢复时长",
            "nexora_alert_open_duration_oldest_seconds",
            0,
            20,
            4,
            4,
            unit="dtdhms",
            graph_mode="none",
            thresholds=[
                {"color": NEUTRAL_COLOR, "value": None},
                {"color": WARNING_COLOR, "value": 3600},
                {"color": CRITICAL_COLOR, "value": 86400},
            ],
        ),
        stat_panel(
            12,
            "未恢复告警时长 P95",
            "nexora_alert_open_duration_p95_seconds",
            4,
            20,
            4,
            4,
            unit="dtdhms",
            graph_mode="none",
        ),
        stat_panel(
            13,
            "24h MTTA",
            "nexora_alert_mtta_seconds_24h",
            8,
            20,
            4,
            4,
            unit="s",
            description="告警创建到首次确认的平均时间。",
        ),
        stat_panel(
            14,
            "24h MTTR",
            "nexora_alert_mttr_seconds_24h",
            12,
            20,
            4,
            4,
            unit="s",
            description="告警创建到恢复的平均时间。",
        ),
        stat_panel(
            15,
            "重复未恢复告警",
            "nexora_alert_duplicate_open_events",
            16,
            20,
            4,
            4,
            unit="none",
            thresholds=open_thresholds,
            description="相同告警未恢复时，重复记录超出 1 条的数量。",
        ),
        stat_panel(
            16,
            "24h 重试通知数",
            "nexora_alert_retried_deliveries_24h",
            20,
            20,
            4,
            4,
            unit="none",
        ),
        timeseries_panel(
            17,
            "告警处置时长趋势（24h 滚动均值 / P95）",
            [
                {"expr": "nexora_alert_mtta_seconds_24h", "legendFormat": "MTTA 均值", "refId": "A"},
                {"expr": "nexora_alert_mtta_p95_seconds_24h", "legendFormat": "MTTA P95", "refId": "B"},
                {"expr": "nexora_alert_mttr_seconds_24h", "legendFormat": "MTTR 均值", "refId": "C"},
                {"expr": "nexora_alert_mttr_p95_seconds_24h", "legendFormat": "MTTR P95", "refId": "D"},
            ],
            0,
            24,
            12,
            8,
            unit="s",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
        timeseries_panel(
            18,
            "未恢复告警持续时长（最久 / P95）",
            [
                {"expr": "nexora_alert_open_duration_oldest_seconds", "legendFormat": "最久未恢复", "refId": "A"},
                {"expr": "nexora_alert_open_duration_p95_seconds", "legendFormat": "未恢复时长 P95", "refId": "B"},
            ],
            12,
            24,
            12,
            8,
            unit="s",
            legend_display_mode="list",
            legend_placement="bottom",
            legend_calcs=["lastNotNull", "max"],
        ),
    ]
    panels = insert_section_rows(panels, [
        ("告警与通知概览", 0),
        ("告警生命周期与投递趋势", 4),
        ("告警处置效率", 20),
    ])
    panels = normalize_summary_cards(panels)

    return {
        "annotations": {"list": []},
        "editable": false,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "1m",
        "schemaVersion": 39,
        "tags": ["nexora", "monitoring", "alerts", "notifications"],
        "templating": {"list": []},
        "time": {"from": "now-24h", "to": "now"},
        "timezone": "browser",
        "title": "12 告警处置与通知效果",
        "description": "展示系统级告警持续时长、MTTA、MTTR、相同 dedupe key 的并发重复事件，以及通知终态投递成功/失败和重试；不包含租户、设备、告警标题、目标地址或收件人信息。",
        "uid": "nexora-alert-operations",
        "version": DASHBOARD_VERSION,
    }


def iter_panels(panels):
    """Yield dashboard panels recursively, including any nested row panels."""
    for panel in panels or []:
        yield panel
        yield from iter_panels(panel.get("panels"))


def apply_v2_presentation(dashboards):
    """Apply the checked-in V2 field presentation without changing queries."""
    try:
        with PRESENTATION_CONFIG_PATH.open(encoding="utf-8") as source:
            presentation = json.load(source)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Unable to load V2 dashboard presentation config: {PRESENTATION_CONFIG_PATH}"
        ) from exc

    if presentation.get("schema_version") != 1 or presentation.get("skill_version") != "2.0.0":
        raise ValueError("Unsupported or missing V2 dashboard presentation schema/version")

    presentation_dashboards = presentation.get("dashboards")
    if not isinstance(presentation_dashboards, dict):
        raise ValueError("V2 dashboard presentation config must contain a dashboards map")

    catalog_by_uid = {data.get("uid"): (name, data) for name, data in dashboards}
    if set(catalog_by_uid) != set(presentation_dashboards):
        missing = sorted(set(catalog_by_uid) - set(presentation_dashboards))
        unknown = sorted(set(presentation_dashboards) - set(catalog_by_uid))
        raise ValueError(f"V2 dashboard UID mismatch; missing={missing}, unknown={unknown}")

    for uid, expected_dashboard in presentation_dashboards.items():
        source_name, dashboard = catalog_by_uid[uid]
        if dashboard.get("title") != expected_dashboard.get("title"):
            raise ValueError(f"{source_name}: V2 dashboard title mismatch for UID {uid}")

        actual_panels = {}
        for panel in iter_panels(dashboard.get("panels")):
            panel_id = str(panel.get("id"))
            if panel_id in actual_panels:
                raise ValueError(f"{source_name}: duplicate panel ID {panel_id}")
            actual_panels[panel_id] = panel

        expected_panels = expected_dashboard.get("panels")
        if not isinstance(expected_panels, dict) or set(actual_panels) != set(expected_panels):
            expected_ids = set(expected_panels or {})
            actual_ids = set(actual_panels)
            raise ValueError(
                f"{source_name}: V2 panel ID mismatch; "
                f"missing={sorted(expected_ids - actual_ids)}, "
                f"unknown={sorted(actual_ids - expected_ids)}"
            )

        for panel_id, expected_panel in expected_panels.items():
            panel = actual_panels[panel_id]
            if panel.get("title", "") != expected_panel.get("title", ""):
                raise ValueError(f"{source_name}: title mismatch for panel {panel_id}")
            if panel.get("type", "") != expected_panel.get("type", ""):
                raise ValueError(f"{source_name}: type mismatch for panel {panel_id}")
            if "fieldConfig" in expected_panel:
                panel["fieldConfig"] = deepcopy(expected_panel["fieldConfig"])
            else:
                panel.pop("fieldConfig", None)


def validate_query_delimiters(query, context):
    """Reject malformed grouping before provisioning, without parsing PromQL.

    Label regexes and strings can contain delimiters. Ignore their contents
    and escaped quotes; a MetricsQL/PromQL parser is still needed to verify
    syntax and execution semantics beyond balanced grouping.
    """
    stack = []
    closing = {")": "(", "]": "[", "}": "{"}
    quote = None
    escaped = False
    comment = False
    for offset, char in enumerate(query):
        if comment:
            comment = char != "\n"
            continue
        if quote:
            if escaped:
                escaped = False
            elif char == "\\" and quote != "`":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ('"', "'", "`"):
            quote = char
        elif char == "#":
            comment = True
        elif char in "([{":
            stack.append(char)
        elif char in closing:
            if not stack or stack.pop() != closing[char]:
                raise ValueError(f"{context}: unmatched {char!r} at offset {offset}")
    if quote or stack:
        raise ValueError(f"{context}: unclosed query string or delimiter")


def validate_dashboard(source_name, dashboard):
    """Validate the generated top-level dashboard contract before writing it."""
    uid = dashboard.get("uid")
    title = dashboard.get("title")
    assert isinstance(uid, str) and uid, f"{source_name}: missing uid"
    assert isinstance(title, str) and title, f"{source_name}: missing title"
    expected_version = {"nexora-outbound-probe-quality": WAN_DASHBOARD_VERSION,
                        "nexora-wan-circuits": WAN_CIRCUITS_DASHBOARD_VERSION}.get(uid, DASHBOARD_VERSION)
    assert dashboard.get("version") == expected_version, f"{source_name}: stale version"

    panels = dashboard.get("panels") or []
    panel_ids = [panel.get("id") for panel in iter_panels(panels)]
    assert all(panel_id is not None for panel_id in panel_ids), f"{source_name}: panel without id"
    assert len(panel_ids) == len(set(panel_ids)), f"{source_name}: duplicate panel id"

    for panel in iter_panels(panels):
        for target in panel.get("targets", []):
            expression = target.get("expr")
            if isinstance(expression, str) and expression:
                validate_query_delimiters(
                    expression,
                    f"{source_name}: panel {panel['id']}/{target.get('refId', '?')}",
                )

    occupied = {}
    for panel in panels:
        grid = panel.get("gridPos") or {}
        try:
            x, y, width, height = (int(grid[key]) for key in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError) as exc:
            raise AssertionError(f"{source_name}: invalid grid for panel {panel.get('id')}") from exc
        assert 0 <= x < 24 and 0 < width <= 24 and x + width <= 24, (
            f"{source_name}: panel {panel.get('id')} outside grid width"
        )
        assert y >= 0 and height > 0, f"{source_name}: invalid grid height"
        for cell_y in range(y, y + height):
            for cell_x in range(x, x + width):
                previous = occupied.get((cell_x, cell_y))
                assert previous is None, (
                    f"{source_name}: panel {panel.get('id')} overlaps panel {previous}"
                )
                occupied[(cell_x, cell_y)] = panel.get("id")




NOC_COLLAPSED_ROW_TITLES = {
    "nexora-network-overview": {"近期链路状态变动"},
    "nexora-network-device": {"接口诊断"},
    "nexora-network-interface": {"链路质量", "接口状态"},
    "nexora-interface-detail": {"接口状态", "CMDB 利用率阈值判断", "光模块功率（SNMP DOM）"},
    "nexora-network-wireless": {"Radio 热点", "SSID / BSS 客户端明细", "无线专网流量"},
    "nexora-network-outbound": {"链路质量与异常排行"},
    "nexora-outbound-probe-quality": {"WAN 接口健康与流量"},
    "nexora-linux-metrics": {"磁盘空间、网络与会话"},
    "nexora-windows-metrics": {"网络与非运行关键服务", "关键服务运行清单"},
    "nexora-platform-health": {"容器资源与观测"},
    "nexora-postgres-performance": {"统计重置说明"},
    "nexora-alert-operations": {"告警处置效率"},
}

NOC_QUICK_NAV_DASHBOARDS = (
    ("nexora-network-overview", "全网总览"),
    ("nexora-network-device", "单设备详情"),
    ("nexora-network-interface", "接口全景"),
    ("nexora-network-wireless", "无线专网"),
    ("nexora-outbound-probe-quality", "出口质量"),
    ("nexora-monitoring-health", "采集健康"),
    ("nexora-telemetry-realtime", "Telemetry 实时"),
)

NOC_V3_PANEL_TYPE_UPGRADES = {
    # Percentage / Ratio / SLA KPIs -> Sleek Arc Gauge Dials
    ("nexora-network-wireless", 6): "gauge",
    ("nexora-network-outbound", 3): "gauge",
    ("nexora-network-outbound", 4): "gauge",
    ("nexora-linux-metrics", 3): "gauge",
    ("nexora-linux-metrics", 4): "gauge",
    ("nexora-windows-metrics", 2): "gauge",
    ("nexora-windows-metrics", 3): "gauge",
    ("nexora-interface-detail", 3): "gauge",
    ("nexora-interface-detail", 4): "gauge",
    ("nexora-outbound-probe-quality", 2): "gauge",
    ("nexora-outbound-probe-quality", 6): "gauge",
    ("nexora-outbound-probe-quality", 13): "gauge",
    ("nexora-alert-operations", 6): "gauge",
    ("nexora-postgres-performance", 7): "gauge",
    # Categorical Distributions -> Vibrant Donut Pie Charts
    ("nexora-network-wireless", 8): "piechart",
    ("nexora-alert-operations", 8): "piechart",
    ("nexora-alert-operations", 10): "piechart",
    # Multi-Protocol SLA Comparison -> Horizontal LCD Bar Gauge
    ("nexora-outbound-probe-quality", 11): "bargauge",
}

NOC_V3_NO_SPARKLINE_STATS = {
    ("nexora-wan-circuits", 38),
    ("nexora-wan-circuits", 39),
    ("nexora-wan-circuits", 43),
    ("nexora-platform-health", 5),
    ("nexora-platform-health", 15),
    ("nexora-postgres-performance", 1),
    ("nexora-postgres-performance", 2),
}

NOC_V3_DASHBOARD_DESCRIPTIONS = {
    "nexora-network-overview": "全网核心运行态势一屏总览：汇集 SNMP 抓取目标规模、总吞吐波形、无线终端规模及 CPU/内存/温度热点排行。点击排行中的设备名可直接下钻至单设备详情。",
    "nexora-network-device": "单台网络设备深度体检视图：集中呈现最近一次 SNMP 抓取状态、CPU/内存仪表盘、单板温度、风扇电源、光模块光功率及端口实时流量。",
    "nexora-network-wireless": "企业无线专网全景监控：实时掌握 AC 与 AP 在线率、关联终端走势、AP 状态分布、高负载 Radio 热点及 SSID/BSS 业务分布。",
    "nexora-network-interface": "全网接口流量与链路健康全景：实时追踪聚合吞吐、双向速率 Top10、端口利用率与错包/丢包波动；点击接口名称可下钻单端口详情。",
    "nexora-interface-detail": "单个网络端口精细化诊断视图：提供双向带宽与利用率仪表盘、P95 容量画像、包型构成、错包丢包、链路震荡及光模块收发光功率趋势。",
    "nexora-monitoring-health": "SNMP 采集引擎健康与性能大盘：直观监控在线/失败采集目标、设备轮询耗时与样本量趋势，快速定位超时或采集异常设备。",
    "nexora-network-outbound": "互联网出口与 WAN 专线专题视图：请先在顶部选择出口设备及确认的 WAN 端口，实时掌握出入口带宽波形、利用率水位与错包丢包。",
    "nexora-linux-metrics": "Linux 服务器核心性能大盘：覆盖主机 CPU 负载、内存与交换分区分布、磁盘吞吐与容量热点、网卡收发流量及 TCP 活跃会话。",
    "nexora-windows-metrics": "Windows 服务器运行态势监控：集中展示主机 CPU 与内存水位、逻辑磁盘剩余空间告警、系统进程线程、网卡流量及关键服务运行状态。",
    "nexora-platform-health": "Nexora 监控平台自身健康度看板：实时巡检采集端点可达性、数据写入队列、VictoriaMetrics 存储水位及核心容器资源占用。",
    "nexora-outbound-probe-quality": "系统级出向探测，展示 ICMP、HTTP、TCP 和 DNS 的可用率、响应时延及历史趋势。",
    "nexora-alert-operations": "告警运营效率与通知触达复盘：全面量化未恢复告警分布、24 小时告警生命周期、通知投递成功率及 MTTA/MTTR 响应处置效率。",
    "nexora-postgres-performance": "PostgreSQL 数据库核心性能透视：聚焦 SQL 调用速率、执行耗时、共享缓冲区 缓存命中率及慢查询 查询 ID Top10 排行。",
}

NOC_V3_PANEL_DESCRIPTIONS = {
    # 01 网络总览
    ("nexora-network-overview", 6): "统计24小时内状态有变化且当前 Down 的已启用端口，帮助快速聚焦新发故障。",
    ("nexora-network-overview", 12): "按近 5 分钟收发总吞吐速率排序，快速识别全网流量最繁忙的骨干设备。",
    ("nexora-network-overview", 14): "仅列出近 24 小时内状态变动且当前仍 Down 的启用接口，长期稳定 Down 的接口不在此列；点击接口可直接下钻。",
    ("nexora-network-overview", 15): "展示各设备最高核心 CPU 利用率 Top10，点击设备名可一键下钻单设备硬件详情。",
    # 02 设备详情
    ("nexora-network-device", 1): "当前资产的身份信息与最近一次 SNMP 抓取结果，每个采集模块一行；抓取成功不等于设备业务面可达。",
    ("nexora-network-device", 6): "当前检测到告警或故障的硬件部件总数；一切正常时显示 0。",
    ("nexora-network-device", 7): "暂无法判定健康状态的硬件部件数；全部识别正常时显示 0。",
    ("nexora-network-device", 14): "分内存池展示已用空间、总容量与实时使用率，便于排查单板内存泄漏。",
    ("nexora-network-device", 17): "汇总风扇、电源等关键硬件的实时运行状态；特殊厂商状态码会保留原值以供核对。",
    ("nexora-network-device", 18): "展示各电源模块当前实时输出功率（瓦特），辅助评估机框负载与冗余余量。",
    # 03 无线专网
    ("nexora-network-wireless", 1): "纳管为已纳管 AP 总量；离线 AP 建议优先排查供电与上联链路。",
    ("nexora-network-wireless", 5): "信道或空口利用率达到 75% 以上的高负载射频数，用于快速定位无线拥堵热点。",
    ("nexora-network-wireless", 9): "列出所有纳管 AP 的实时在线状态与基础信息，失联 AP 会高亮标出。",
    ("nexora-network-wireless", 10): "按当前接入终端数由高到低排列，快速定位高密度接入区域。",
    ("nexora-network-wireless", 12): "按射频接入单元（BSS）统计实时终端连接数，辅助定位热点频段。",
    ("nexora-network-wireless", 13): "按无线业务名称（SSID）汇总当前在线终端规模，直观反映各无线网段负载。",
    ("nexora-network-wireless", 15): "在线只统计通信正常的无线控制器；离线为纳管 AC 数减在线数。",
    ("nexora-network-wireless", 17): "无线控制器聚合上行/入向总流量速率。",
    ("nexora-network-wireless", 18): "无线控制器聚合下行/出向总流量速率。",
    ("nexora-network-wireless", 19): "无线控制器接口双向吞吐走势（入向上方、出向镜像下方），反映整体无线业务流量波峰。",
    ("nexora-network-wireless", 20): "按 AC 端口实时收发总吞吐排名，快速识别无线汇聚链路瓶颈。",
    ("nexora-network-wireless", 22): "按 AP 连续在线运行天数排名，快速识别刚重启或长期稳定运行的节点。",
    # 04 接口全景
    ("nexora-network-interface", 14): "展示端口管理状态与运行状态；默认聚焦已启用但运行 Down 的异常端口，可通过顶部筛选查看停用端口。",
    # 09 接口详情
    ("nexora-interface-detail", 18): "展示端口实测光功率（接收/发送，dBm）；阈值因模块而异，过低时请排查光纤衰耗。",
    # 10 监控平台健康
    ("nexora-monitoring-health", 10): "已成功采集到内存指标的设备数；未覆盖设备可能暂不支持对应采集规则。",
    ("nexora-monitoring-health", 11): "已成功采集到温度传感器的设备数；不同机型安全温度区间存在差异。",
    ("nexora-platform-health", 1): "在线为可访问的监控端点（非容器数）；失败为 0 表示无失败，无样本时仍显示暂无数据。",
    ("nexora-platform-health", 5): "监控后端核心数据库连通性状态，正常时显示在线。",
    ("nexora-platform-health", 7): "各平台监控端点历史可达性阶梯走势，断崖下跌即代表服务短暂不可达。",
    ("nexora-platform-health", 9): "列出所有平台组件采集端点的实时抓取状态与耗时，便于定位内部组件异常。",
    ("nexora-platform-health", 10): "采集代理等待推送至时序库的积压数据量，持续飙升说明写入出现瓶颈。",
    ("nexora-platform-health", 13): "可用为磁盘剩余空间；已用为监控数据量，不代表磁盘使用率。",
    ("nexora-platform-health", 15): "时序库当前写入状态：正常为可写，若触发只读请立即核查磁盘剩余空间。",
    ("nexora-platform-health", 19): "当前纳入资源观测的平台应用容器总数。",
    ("nexora-platform-health", 20): "展示各应用容器的最近观测时间戳与基础元数据。",
    # 11 WAN 链路健康与拨测质量
    ("nexora-outbound-probe-quality", 12): "对比 ICMP、HTTP、TCP、DNS 各协议近 24 小时平均响应时延，快速识别应用层或网络层劣化。",
    # 12 告警处置与通知效果
    ("nexora-alert-operations", 6): "近 24 小时已完成发送的通知中成功触达的比例，衡量告警通道可靠性。",
    ("nexora-alert-operations", 13): "平均首次响应时间（MTTA）：从告警产生到运维人员首次确认的平均耗时。",
    ("nexora-alert-operations", 14): "平均故障恢复时间（MTTR）：从告警产生到问题彻底恢复的平均耗时。",
    ("nexora-alert-operations", 15): "同一故障在未恢复期间持续触发的重复告警数，过高说明存在告警风暴或抑制规则待优化。",
    # 13 PostgreSQL
    ("nexora-postgres-performance", 1): "数据库监控采集器当前在线连通状态。",
    ("nexora-postgres-performance", 2): "慢查询与语句统计模块（pg_stat_statements）的指标采集状态。",
    ("nexora-postgres-performance", 3): "所选数据库近 5 分钟每秒 SQL 执行次数（QPS），反映数据库整体访问热度。",
    ("nexora-postgres-performance", 4): "单位时间内消耗的 SQL 累计执行秒数；高并发场景下该值可能大于 1。",
    ("nexora-postgres-performance", 5): "单次 SQL 执行的加权平均耗时（毫秒），突增通常意味着出现锁等待或慢查询。",
    ("nexora-postgres-performance", 6): "每秒 SQL 返回或影响的记录行数，用于衡量批量读写压力。",
    ("nexora-postgres-performance", 7): "数据库 共享缓冲区 缓存命中率（通常建议 >95%），反映整体缓存效率，非单条 SQL 指标。",
    ("nexora-postgres-performance", 10): "按累计耗时速率排名的 Top10 热点 查询 ID（已脱敏，不展示原始 SQL 文本）。",
    ("nexora-postgres-performance", 11): "按平均单次执行耗时排名的 Top10 最慢 查询 ID，建议优先针对性优化索引。",
}

NOC_V3_TEXT_PANEL_CONTENTS = {
    ("nexora-postgres-performance", 12): (
        "**统计口径提示**：本页速率指标基于 5 分钟滚动窗口自动计算，可平滑处理常规计数器归零。\n\n"
        "若管理员手动执行过 `pg_stat_statements_reset()` 重置统计信息，累计数据将重新归零；"
        "由于当前采集器暂未暴露扩展重置时间戳，本页无法显示具体重置时点。"
    ),
}



def _collapse_secondary_rows(panels, collapsed_titles):
    """Fold secondary deep-dive rows into collapsed Grafana rows so initial load
    skips their PromQL queries and keeps the first two screens clean."""
    if not collapsed_titles:
        return panels

    ordered = sorted(
        panels,
        key=lambda item: (
            int((item.get("gridPos") or {}).get("y", 0)),
            int((item.get("gridPos") or {}).get("x", 0)),
        ),
    )
    row_indices = [idx for idx, item in enumerate(ordered) if item.get("type") == "row"]
    if not row_indices:
        return panels

    # Group panels under their preceding row
    result = []
    prefix_end = row_indices[0]
    result.extend(ordered[:prefix_end])

    current_y = 0
    if result:
        current_y = max(
            int((p.get("gridPos") or {}).get("y", 0)) + int((p.get("gridPos") or {}).get("h", 0))
            for p in result
        )

    for pos, row_idx in enumerate(row_indices):
        row = deepcopy(ordered[row_idx])
        next_row_idx = row_indices[pos + 1] if pos + 1 < len(row_indices) else len(ordered)
        section_children = [deepcopy(p) for p in ordered[row_idx + 1 : next_row_idx]]
        old_row_y = int((row.get("gridPos") or {}).get("y", 0))
        row_h = int((row.get("gridPos") or {}).get("h", 1))
        row["gridPos"]["y"] = current_y
        if row.get("title") in collapsed_titles and section_children:
            row["collapsed"] = True
            # Keep relative child y offsets cleanly normalized under the row
            for child in section_children:
                child_y = int((child.get("gridPos") or {}).get("y", old_row_y + 1))
                child["gridPos"]["y"] = max(0, child_y - old_row_y)
            row["panels"] = section_children
            result.append(row)
            current_y += row_h
        else:
            row["collapsed"] = False
            row["panels"] = []
            result.append(row)
            delta_y = current_y - old_row_y
            section_bottom = current_y + row_h
            for child in section_children:
                child_y = int((child.get("gridPos") or {}).get("y", old_row_y + 1)) + delta_y
                child["gridPos"]["y"] = child_y
                section_bottom = max(section_bottom, child_y + int((child.get("gridPos") or {}).get("h", 1)))
                result.append(child)
            current_y = section_bottom

    return result


def _build_noc_quick_links(current_uid):
    links = []
    for target_uid, title in NOC_QUICK_NAV_DASHBOARDS:
        if target_uid == current_uid:
            continue
        links.append({
            "asDropdown": False,
            "icon": "dashboard",
            "includeVars": False,
            "keepTime": True,
            "tags": [],
            "targetBlank": False,
            "title": title,
            "tooltip": f"切换到 {title}",
            "type": "link",
            "url": f"/grafana/d/{target_uid}/{target_uid}",
        })
    if current_uid == "nexora-outbound-probe-quality":
        links.append({
            "type": "link", "title": "专线监控", "icon": "dashboard", "keepTime": True,
            "includeVars": False, "targetBlank": False, "url": "/grafana/d/nexora-wan-circuits/nexora-wan-circuits",
        })
    if current_uid == "nexora-wan-circuits":
        links.append({
            "asDropdown": False,
            "icon": "external link",
            "includeVars": False,
            "keepTime": False,
            "tags": [],
            "targetBlank": False,
            "title": "专线告警明细",
            "tooltip": "在新标签页打开 Nexora 专线告警事件列表",
            "type": "link",
            "url": "/monitor/outbound?view=alerts",
        })
    links.append({
        "asDropdown": False,
        "icon": "external link",
        "includeVars": False,
        "keepTime": False,
        "tags": [],
        "targetBlank": True,
        "title": "返回 Nexora 监控",
        "tooltip": "在新标签页打开 Nexora 网络监控页面",
        "type": "link",
        "url": f"/monitor/dashboards?dashboard={current_uid}",
    })
    return links


def apply_noc_v3_panel_types(dashboards):
    """Apply NOC V3 panel visualization type upgrades prior to V2 fieldConfig validation."""
    for _, dashboard in dashboards:
        uid = str(dashboard.get("uid") or "")
        for panel in iter_panels(dashboard.get("panels")):
            pid = panel.get("id")
            upgraded_type = NOC_V3_PANEL_TYPE_UPGRADES.get((uid, pid))
            if upgraded_type:
                panel["type"] = upgraded_type


def _apply_noc_v3_panel_options(uid, panels):
    """Upgrade panel display options (Arc Gauges, Donut Pies, LCD BarGauges,
    sparkline KPI cards, rich bottom-table legends, synced tooltips) without
    mutating fieldConfig or PromQL."""
    for panel in iter_panels(panels):
        ptype = panel.get("type")
        pid = panel.get("id")
        if ptype == "gauge":
            panel["options"] = {
                "orientation": "auto",
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "showThresholdLabels": False,
                "showThresholdMarkers": True,
                "sizing": "auto",
                "minVizWidth": 75,
                "minVizHeight": 75,
            }
        elif ptype == "piechart":
            panel["options"] = {
                "pieType": "donut",
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "displayLabels": ["percent"],
                "legend": {
                    "displayMode": "table",
                    "placement": "right",
                    "showLegend": True,
                    "values": ["value", "percent"],
                },
                "tooltip": {"mode": "single", "sort": "desc"},
            }
        elif ptype == "bargauge":
            panel["options"] = {
                "displayMode": "lcd",
                "orientation": "horizontal",
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "showUnfilled": True,
                "valueMode": "color",
                "namePlacement": "auto",
                "minVizWidth": 8,
                "minVizHeight": 16,
                "sizing": "auto",
            }
        elif ptype == "timeseries":
            opts = deepcopy(panel.get("options") or {})
            opts["tooltip"] = {"mode": "multi", "sort": "desc"}
            existing_legend = opts.get("legend") or {}
            if not (uid == "nexora-network-device" and existing_legend.get("displayMode") == "list"):
                opts["legend"] = {
                    "calcs": ["lastNotNull", "max", "mean"],
                    "displayMode": "table",
                    "placement": "bottom",
                    "showLegend": True,
                }
            panel["options"] = opts
        elif ptype == "stat":
            opts = deepcopy(panel.get("options") or {})
            opts["colorMode"] = "background"
            opts["graphMode"] = "none" if (uid, pid) in NOC_V3_NO_SPARKLINE_STATS else "area"
            opts["justifyMode"] = "center"
            opts.setdefault("textMode", "auto")
            opts["wideLayout"] = True
            opts.setdefault("text", {"titleSize": 13, "valueSize": 28})
            opts.setdefault("orientation", "auto")
            opts.setdefault("reduceOptions", {"calcs": ["lastNotNull"], "fields": "", "values": False})
            panel["options"] = opts


def apply_noc_v3_polish(dashboards):
    """Apply NOC V3 visualization & usability polish (Arc Gauges, Donut Pies,
    LCD BarGauges, sparkline KPIs, collapsible deep-dive rows, quick nav links)
    while preserving every panel ID, query, and V2 fieldConfig contract."""
    for _, dashboard in dashboards:
        uid = str(dashboard.get("uid") or "")
        _apply_noc_v3_panel_options(uid, dashboard.get("panels") or [])
        collapsed_titles = NOC_COLLAPSED_ROW_TITLES.get(uid)
        if collapsed_titles:
            dashboard["panels"] = _collapse_secondary_rows(dashboard.get("panels") or [], collapsed_titles)
        if uid in NOC_V3_DASHBOARD_DESCRIPTIONS:
            dashboard["description"] = NOC_V3_DASHBOARD_DESCRIPTIONS[uid]
        for panel in iter_panels(dashboard.get("panels")):
            pid = panel.get("id")
            if (uid, pid) in NOC_V3_PANEL_DESCRIPTIONS:
                panel["description"] = NOC_V3_PANEL_DESCRIPTIONS[(uid, pid)]
            if panel.get("type") == "text" and (uid, pid) in NOC_V3_TEXT_PANEL_CONTENTS:
                panel.setdefault("options", {})["content"] = NOC_V3_TEXT_PANEL_CONTENTS[(uid, pid)]
        if not dashboard.get("links"):
            dashboard["links"] = _build_noc_quick_links(uid)
        dashboard["graphTooltip"] = 1


def apply_dashboard_navigation_defaults(dashboards, navigation):
    """Use the checked-in navigation manifest for Grafana time and refresh defaults."""
    ranges_by_uid = {
        dashboard["uid"]: dashboard["defaultTimeRange"]
        for dashboard in navigation["dashboards"]
    }
    default_refresh_rate = navigation["defaultRefreshRate"]

    for _, dashboard in dashboards:
        dashboard["refresh"] = default_refresh_rate
        default_time_range = ranges_by_uid.get(dashboard.get("uid"))
        if default_time_range is None:
            continue
        time_config = dashboard.get("time")
        if not isinstance(time_config, dict):
            time_config = {}
            dashboard["time"] = time_config
        time_config["from"] = f"now-{default_time_range}"
        time_config["to"] = "now"


# Display names for SNMP collection modules (snmp_module label, #49). Keep in sync with
# snmp_modules.display_name; unknown modules fall through and show their raw key.
SNMP_MODULE_DISPLAY_NAMES = {
    "generic_ifmib_interface_std": "通用接口（IF-MIB）",
    "generic_system_std": "通用系统（SNMPv2-MIB）",
}


def with_snmp_module_display(expr):
    """Rewrite snmp_module values to Chinese display names for tables and legends."""
    for module_key, display_name in SNMP_MODULE_DISPLAY_NAMES.items():
        expr = f'label_replace({expr}, "snmp_module", "{display_name}", "snmp_module", "{module_key}")'
    return expr


def hide_snmp_module_table_columns(dashboards):
    """#49: snmp_module distinguishes per-module scrape targets; hide it in tables unless a panel opts in."""
    for _, dashboard in dashboards:
        for panel in iter_panels(dashboard.get("panels")):
            if panel.get("type") != "table":
                continue
            expressions = " ".join(str(target.get("expr") or "") for target in panel.get("targets") or [])
            if NETWORK_JOB not in expressions:
                continue
            for transformation in panel.get("transformations") or []:
                if transformation.get("id") != "organize":
                    continue
                options = transformation.setdefault("options", {})
                excluded = options.get("excludeByName")
                if not isinstance(excluded, dict):
                    excluded = {}
                    options["excludeByName"] = excluded
                excluded.setdefault("snmp_module", True)


_RATE_FUNCTION_RE = re.compile(r"(?<![A-Za-z0-9_:])(rate|irate|increase)\(")
_FIXED_RATE_WINDOW_RE = re.compile(r"\[(?:1|2|5)m\]\s*$")


def rate_window_to_rate_interval(expr: str) -> str:
    """Review #57: use $__rate_interval for fixed 1m/2m/5m rate windows.

    A fixed [5m] window samples only the last five minutes of each step, so a
    7-day or 30-day trend misses peaks between points. Only the window that
    closes a rate()/irate()/increase() call is rewritten; subquery steps such
    as [24h:5m] and other range functions are left alone.
    """
    if not expr or "[" not in expr:
        return expr
    replacements: list[tuple[int, int]] = []
    for match in _RATE_FUNCTION_RE.finditer(expr):
        depth = 0
        position = match.end() - 1
        end = None
        for index in range(position, len(expr)):
            char = expr[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end is None:
            continue
        inner = expr[match.end():end]
        window = _FIXED_RATE_WINDOW_RE.search(inner)
        if window is None:
            continue
        start = match.end() + window.start()
        stop = match.end() + window.end()
        replacements.append((start, stop))
    for start, stop in sorted(replacements, reverse=True):
        expr = expr[:start] + "[$__rate_interval]" + expr[stop:]
    return expr


def apply_rate_interval_to_trend_panels(dashboards):
    """Rewrite fixed rate windows in time-series panels only (review #57)."""
    for _, dashboard in dashboards:
        for panel in iter_panels(dashboard.get("panels")):
            if panel.get("type") != "timeseries":
                continue
            for target in panel.get("targets") or []:
                expr = target.get("expr")
                if isinstance(expr, str):
                    target["expr"] = rate_window_to_rate_interval(expr)


INSTANT_QUERY_DASHBOARD_UIDS = frozenset({
    "nexora-alert-operations",
    "nexora-outbound-probe-quality",
    "nexora-telemetry-realtime",
})


def apply_instant_queries_to_single_value_panels(dashboards):
    """Review #65: single-value panels without a sparkline use instant queries.

    Range queries there cost extra and, when data stops, keep showing an old
    value through lastNotNull. Panels whose query depends on the range
    (``$__range``/``$__interval``) or that draw a sparkline are left alone.
    """
    for _, dashboard in dashboards:
        if dashboard.get("uid") not in INSTANT_QUERY_DASHBOARD_UIDS:
            continue
        for panel in iter_panels(dashboard.get("panels")):
            panel_type = panel.get("type")
            if panel_type not in {"stat", "gauge", "piechart", "bargauge"}:
                continue
            if panel_type == "stat" and ((panel.get("options") or {}).get("graphMode") or "none") != "none":
                continue
            for target in panel.get("targets") or []:
                expr = str(target.get("expr") or "")
                if "$__range" in expr or "$__interval" in expr or "$__rate_interval" in expr:
                    continue
                target["instant"] = True
                target["range"] = False


def apply_outbound_interface_defaults(dashboards):
    """Review #66: the outbound dashboard opens on WAN/Internet ports instead of blank."""
    for _, dashboard in dashboards:
        if dashboard.get("uid") != "nexora-network-outbound":
            continue
        for variable in (dashboard.get("templating") or {}).get("list") or []:
            if variable.get("name") == "interface_role":
                variable["multi"] = True
                variable["current"] = {"selected": True, "text": ["wan", "internet"], "value": ["wan", "internet"]}
            elif variable.get("name") == "interface":
                variable["includeAll"] = True
                variable["allValue"] = ".*"
                variable["current"] = {"selected": True, "text": ["All"], "value": ["$__all"]}


def apply_device_role_value_mappings(dashboards):
    """Translate device-role values only in Grafana table display fields."""
    mapping_options = DEVICE_ROLE_VALUE_MAPPINGS[0]["options"]
    role_source_fields = {"role", "device_role", "deviceRole", "nexora_role"}

    for _, dashboard in dashboards:
        for panel in iter_panels(dashboard.get("panels")):
            if panel.get("type") != "table":
                continue

            # Only add an override when the table actually exposes a role field.
            # This keeps generated dashboards without role columns unchanged.
            field_names = set()
            for transformation in panel.get("transformations") or []:
                options = transformation.get("options") or {}
                rename_by_name = options.get("renameByName") or {}
                if not isinstance(rename_by_name, dict):
                    continue
                field_names.update(
                    str(target)
                    for source, target in rename_by_name.items()
                    if source in role_source_fields and target
                )
                index_by_name = options.get("indexByName") or {}
                excluded = options.get("excludeByName") or {}
                field_names.update(
                    source
                    for source in role_source_fields
                    if source in index_by_name
                    and source not in rename_by_name
                    and not excluded.get(source)
                )

            if not field_names:
                expressions = " ".join(
                    str(target.get("expr") or "")
                    for target in panel.get("targets") or []
                )
                if re.search(r"\b(?:by|without)\s*\([^)]*\b(?:role|device_role)\b", expressions):
                    field_names.add("role")
            if not field_names:
                continue

            field_config = panel.setdefault("fieldConfig", {})
            overrides = field_config.setdefault("overrides", [])
            for field_name in sorted(field_names):
                matcher = {"id": "byName", "options": field_name}
                override = next(
                    (item for item in overrides if item.get("matcher") == matcher),
                    None,
                )
                if override is None:
                    override = {"matcher": matcher, "properties": []}
                    overrides.append(override)

                properties = override.setdefault("properties", [])
                mappings_property = next(
                    (item for item in properties if item.get("id") == "mappings"),
                    None,
                )
                if mappings_property is None:
                    properties.append({
                        "id": "mappings",
                        "value": deepcopy(DEVICE_ROLE_VALUE_MAPPINGS),
                    })
                    continue

                mappings = mappings_property.get("value")
                if not isinstance(mappings, list):
                    mappings = []
                    mappings_property["value"] = mappings
                value_mapping = next(
                    (item for item in mappings if item.get("type") == "value"),
                    None,
                )
                if value_mapping is None:
                    mappings.append(deepcopy(DEVICE_ROLE_VALUE_MAPPINGS[0]))
                else:
                    value_mapping.setdefault("options", {}).update(mapping_options)


def build_dashboard_catalog(frontend_navigation=None):
    dashboard_sources = {
        "nexora-network-overview": ("nexora-network-overview.json", build_overview_dashboard),
        "nexora-network-device": ("nexora-network-device.json", build_device_dashboard),
        "nexora-network-wireless": ("nexora-network-wireless.json", build_wireless_dashboard),
        "nexora-network-interface": ("nexora-network-interface.json", build_interface_dashboard),
        "nexora-interface-detail": ("nexora-interface-detail.json", build_interface_detail_dashboard),
        "nexora-monitoring-health": ("nexora-monitoring-health.json", build_health_dashboard),
        "nexora-network-outbound": ("nexora-network-outbound.json", build_outbound_dashboard),
        "nexora-linux-metrics": ("nexora-linux-metrics.json", build_linux_dashboard),
        "nexora-windows-metrics": ("nexora-windows-metrics.json", build_windows_dashboard),
        "nexora-platform-health": ("nexora-platform-health.json", build_platform_health_dashboard),
        "nexora-outbound-probe-quality": (
            "nexora-outbound-probe-quality.json",
            build_outbound_probe_quality_dashboard,
        ),
        "nexora-wan-circuits": ("nexora-wan-circuits.json", build_wan_circuits_dashboard),
        "nexora-alert-operations": ("nexora-alert-operations.json", build_alert_operations_dashboard),
        "nexora-postgres-performance": (
            "nexora-postgres-performance.json",
            build_postgres_performance_dashboard,
        ),
        "nexora-telemetry-realtime": (
            "nexora-telemetry-realtime.json",
            build_telemetry_dashboard,
        ),
    }
    try:
        with PRESENTATION_CONFIG_PATH.open(encoding="utf-8") as source:
            presentation = json.load(source)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Unable to load dashboard source manifest: {PRESENTATION_CONFIG_PATH}"
        ) from exc
    manifest_uids = list((presentation.get("dashboards") or {}).keys())
    if not manifest_uids:
        raise ValueError("Dashboard presentation manifest is empty")
    missing_sources = sorted(set(manifest_uids) - set(dashboard_sources))
    unregistered_sources = sorted(set(dashboard_sources) - set(manifest_uids))
    if missing_sources or unregistered_sources:
        raise ValueError(
            "Dashboard source manifest mismatch; "
            f"missing_sources={missing_sources}, unregistered_sources={unregistered_sources}"
        )

    dashboards = [
        (dashboard_sources[uid][0], dashboard_sources[uid][1]())
        for uid in manifest_uids
    ]
    uids = [data.get("uid") for _, data in dashboards]
    assert len(uids) == len(set(uids)), "dashboard catalog contains duplicate UIDs"
    apply_noc_v3_panel_types(dashboards)
    apply_v2_presentation(dashboards)
    apply_noc_v3_polish(dashboards)
    apply_dashboard_navigation_defaults(
        dashboards,
        frontend_navigation or build_frontend_dashboard_navigation(),
    )
    hide_snmp_module_table_columns(dashboards)
    apply_rate_interval_to_trend_panels(dashboards)
    apply_device_role_value_mappings(dashboards)
    apply_instant_queries_to_single_value_panels(dashboards)
    apply_outbound_interface_defaults(dashboards)
    apply_nexora_app_links(dashboards)
    return dashboards


# Grafana runs under /grafana (serve_from_sub_path). It prefixes every link that starts
# with "/" with that sub path, and opens same-tab links in its own router, so a plain
# "/monitor/..." link lands on Grafana's 404 page. Dashboards always live at
# /grafana/d/<uid>/<slug>, so walking up three levels reaches the Nexora app root.
NEXORA_APP_LINK_PREFIX = "../../../"
_GRAFANA_INTERNAL_LINK_PREFIXES = ("/grafana/", "/d/", "/dashboards", "/explore")


def nexora_app_url(path):
    return NEXORA_APP_LINK_PREFIX + path.lstrip("/")


def apply_nexora_app_links(dashboards):
    """Point dashboard links to Nexora pages past Grafana's sub path, in a new tab."""
    for _, dashboard in dashboards:
        for link in dashboard.get("links") or []:
            url = str(link.get("url") or "")
            if url.startswith("/") and not url.startswith(_GRAFANA_INTERNAL_LINK_PREFIXES):
                link["url"] = nexora_app_url(url)
                link["targetBlank"] = True


def build_frontend_dashboard_navigation():
    """Return the validated frontend dashboard catalog from the V2 source manifest."""
    try:
        with PRESENTATION_CONFIG_PATH.open(encoding="utf-8") as source:
            presentation = json.load(source)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Unable to load dashboard navigation source: {PRESENTATION_CONFIG_PATH}"
        ) from exc

    source_uids = set((presentation.get("dashboards") or {}).keys())
    navigation = presentation.get("frontend_navigation")
    if not isinstance(navigation, dict):
        raise ValueError("Dashboard frontend_navigation must be an object")

    excluded = navigation.get("excluded_from_navigation") or []
    if not isinstance(excluded, list) or any(not isinstance(uid, str) for uid in excluded):
        raise ValueError("Dashboard excluded_from_navigation must be a string list")
    excluded_uids = set(excluded)
    if not excluded_uids <= source_uids:
        raise ValueError(
            f"Dashboard navigation excludes unknown UIDs: {sorted(excluded_uids - source_uids)}"
        )

    categories_source = navigation.get("categories")
    if not isinstance(categories_source, list) or not categories_source:
        raise ValueError("Dashboard navigation categories must be a non-empty list")
    categories = []
    dashboards = []
    seen_category_ids: set[str] = set()
    seen_dashboard_uids: set[str] = set()
    for category in categories_source:
        if not isinstance(category, dict):
            raise ValueError("Dashboard navigation category must be an object")
        category_id = str(category.get("id") or "").strip()
        label_zh = str(category.get("label_zh") or "").strip()
        label_en = str(category.get("label_en") or "").strip()
        category_dashboards = category.get("dashboards")
        if not category_id or not label_zh or not label_en or not isinstance(category_dashboards, list):
            raise ValueError("Dashboard navigation category requires id, bilingual labels, and dashboards")
        if category_id in seen_category_ids:
            raise ValueError(f"Duplicate dashboard navigation category id: {category_id}")
        seen_category_ids.add(category_id)

        normalized_dashboards = []
        for dashboard in category_dashboards:
            if not isinstance(dashboard, dict):
                raise ValueError("Dashboard navigation entry must be an object")
            uid = str(dashboard.get("uid") or "").strip()
            required_text = (
                "title_zh", "title_en", "description_zh", "description_en",
                "icon", "default_time_range",
            )
            if not uid or any(not str(dashboard.get(field) or "").strip() for field in required_text):
                raise ValueError(f"Dashboard navigation entry has incomplete metadata: {uid or '<empty>'}")
            if uid not in source_uids:
                raise ValueError(f"Dashboard navigation references unknown UID: {uid}")
            if uid in seen_dashboard_uids:
                raise ValueError(f"Dashboard UID appears in multiple navigation groups: {uid}")
            seen_dashboard_uids.add(uid)

            normalized = {
                "uid": uid,
                "titleZh": str(dashboard["title_zh"]).strip(),
                "titleEn": str(dashboard["title_en"]).strip(),
                "descZh": str(dashboard["description_zh"]).strip(),
                "descEn": str(dashboard["description_en"]).strip(),
                "icon": str(dashboard["icon"]).strip(),
                "defaultTimeRange": str(dashboard["default_time_range"]).strip(),
                "categoryId": category_id,
            }
            normalized_dashboards.append(normalized)
            dashboards.append(normalized)

        if not normalized_dashboards:
            raise ValueError(f"Dashboard navigation category has no dashboards: {category_id}")
        categories.append({
            "id": category_id,
            "labelZh": label_zh,
            "labelEn": label_en,
            "dashboardUids": [dashboard["uid"] for dashboard in normalized_dashboards],
        })

    expected_uids = source_uids - excluded_uids
    if seen_dashboard_uids != expected_uids:
        raise ValueError(
            "Dashboard navigation UID mismatch; "
            f"missing={sorted(expected_uids - seen_dashboard_uids)}, "
            f"unregistered={sorted(seen_dashboard_uids - expected_uids)}"
        )
    default_refresh_rate = str(navigation.get("default_refresh_rate") or "").strip()
    if default_refresh_rate != "1m":
        raise ValueError("Dashboard navigation default_refresh_rate must be '1m'")

    return {
        "defaultRefreshRate": default_refresh_rate,
        "categories": categories,
        "dashboards": dashboards,
    }


def render_frontend_dashboard_navigation(navigation):
    serialized = json.dumps(navigation, indent=2, ensure_ascii=False)
    return (
        "// Generated from monitoring/grafana/dashboard_presentation_v2.json. Do not edit manually.\n"
        f"export const GRAFANA_DASHBOARD_NAVIGATION = {serialized} as const;\n"
    )


def build_telemetry_dashboard():
    """Load the separately-authored Telemetry dashboard into the generated catalog."""

    with TELEMETRY_DASHBOARD_SOURCE_PATH.open(encoding="utf-8") as source:
        dashboard = json.load(source)
    if dashboard.get("uid") != "nexora-telemetry-realtime":
        raise ValueError("Telemetry dashboard source has an unexpected UID")
    dashboard["id"] = None
    dashboard["version"] = DASHBOARD_VERSION
    # Review #58: count series by their core identity; quality/unit/value_type
    # labels must not make one series count several times.
    for panel in iter_panels(dashboard.get("panels")):
        for target in panel.get("targets") or []:
            expr = target.get("expr")
            if isinstance(expr, str) and expr.startswith("count(last_over_time({__name__=~\"nexora_telemetry_.*\""):
                inner = expr[len("count("):-1]
                target["expr"] = (
                    "count(count without (quality, unit, value_type, source_path) "
                    f"({inner}))"
                )
    return dashboard


def render_dashboard_json(dashboard):
    return json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n"


def build_generated_artifacts(dashboards, frontend_navigation):
    artifacts = {
        DASHBOARDS_DIR / filename: render_dashboard_json(dashboard)
        for filename, dashboard in dashboards
    }
    artifacts[FRONTEND_DASHBOARD_NAVIGATION_PATH] = render_frontend_dashboard_navigation(
        frontend_navigation
    )
    artifacts[SCOPED_WAN_DASHBOARD_PATH] = render_dashboard_json(build_scoped_wan_dashboard())
    return artifacts


def check_generated_artifacts(artifacts):
    """Report generated-file drift without creating, modifying, or deleting files."""
    differences = []
    for path, expected in artifacts.items():
        try:
            actual = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            actual = None
        if actual == expected:
            continue

        display_path = path.as_posix()
        print(f"Dashboard artifact drift: {display_path}")
        actual_lines = [] if actual is None else actual.splitlines(keepends=True)
        expected_lines = expected.splitlines(keepends=True)
        print("".join(difflib.unified_diff(
            actual_lines,
            expected_lines,
            fromfile=f"checked-in/{path.name}" if actual is not None else f"missing/{path.name}",
            tofile=f"generated/{path.name}",
        )), end="")
        differences.append(path)

    if differences:
        print(f"Dashboard artifact check failed: {len(differences)} file(s) drifted.")
        return 1

    dashboard_count = sum(path.parent == DASHBOARDS_DIR for path in artifacts)
    print(
        "Dashboard artifacts are up to date "
        f"({dashboard_count} JSON dashboards + frontend catalog)."
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate Nexora Grafana dashboards")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dashboard",
        help="Generate only the dashboard with this UID; validate the full catalog first",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Check all generated dashboards and frontend catalog without writing files",
    )
    args = parser.parse_args(argv)

    frontend_navigation = build_frontend_dashboard_navigation()
    dashboards = build_dashboard_catalog(frontend_navigation)
    for fname, data in dashboards:
        validate_dashboard(fname, data)
    if args.check:
        return check_generated_artifacts(
            build_generated_artifacts(dashboards, frontend_navigation)
        )

    if args.dashboard:
        dashboards = [
            (fname, data)
            for fname, data in dashboards
            if data.get("uid") == args.dashboard
        ]
        if not dashboards:
            raise ValueError(f"Unknown dashboard UID: {args.dashboard}")
    DASHBOARDS_DIR.mkdir(parents=True, exist_ok=True)
    FRONTEND_DASHBOARD_NAVIGATION_PATH.parent.mkdir(parents=True, exist_ok=True)
    if args.dashboard:
        artifacts = {
            DASHBOARDS_DIR / filename: render_dashboard_json(dashboard)
            for filename, dashboard in dashboards
        }
        artifacts[FRONTEND_DASHBOARD_NAVIGATION_PATH] = render_frontend_dashboard_navigation(
            frontend_navigation
        )
        if args.dashboard == "nexora-outbound-probe-quality":
            artifacts[SCOPED_WAN_DASHBOARD_PATH] = render_dashboard_json(build_scoped_wan_dashboard())
    else:
        artifacts = build_generated_artifacts(dashboards, frontend_navigation)
    for path, rendered in artifacts.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        print(f"Generated {path}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
