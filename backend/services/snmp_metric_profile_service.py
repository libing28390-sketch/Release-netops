"""Model-scoped, typed SNMP metric profile management."""
from __future__ import annotations
import hashlib
import json
import math
import re
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services.snmp_counter_service import validate_counter_bits
from services.snmp_service import SYS_UPTIME, normalize_interface_config, normalize_metric_oid
_PROFILE_CACHE_TTL = 60.0
_profile_cache: dict[str, dict[str, Any]] | None = None
_profile_cache_expires_at = 0.0
_profile_cache_lock = threading.Lock()
SUPPORTED_METRIC_MODES = ("direct_percent", "direct_value", "used_total_percent", "used_free_percent", "counter_rate_percent", "status_code")
SUPPORTED_AGGREGATIONS = ("first", "average", "max", "min", "sum")
SUPPORTED_COUNTER_UNITS = ("bits", "octets")
SUPPORTED_METRIC_KEYS = ("cpu", "memory", "temperature", "fan", "power_supply", "uptime", "power", "storage", "voltage")
HEALTH_METRIC_KEYS = ("cpu", "memory", "temperature", "fan", "power_supply")
_PROFILE_COLUMNS = (
    "id", "vendor_key", "vendor_name", "model_key", "model_name", "template_name", "source", "official_preset_id",
    "cpu_oid", "memory_oid", "cpu_config_json", "memory_config_json", "metric_definitions_json", "interface_config_json",
    "verification_status", "last_test_at", "last_test_device_id", "last_test_message",
    "interface_verification_status", "interface_last_test_at", "interface_last_test_device_id", "interface_last_test_message",
    "platform_key", "platform_scope_json", "model_pattern", "software_version_scope_json",
    "min_version", "max_version", "excluded_versions_json", "scope_priority",
    "created_at", "updated_at", "updated_by",
)
_DEVICE_ORDER_SQL = (
    "ORDER BY CASE WHEN LOWER(TRIM(COALESCE(status, ''))) = 'online' THEN 0 ELSE 1 END, "
    "CASE WHEN COALESCE(TRIM(ip_address), '') <> '' THEN 0 ELSE 1 END, COALESCE(hostname, ''), id"
)

def _binding(src: str, lbl: str, lbl_en: str, linked: bool, sec: str, metric: str, desc: str, desc_en: str, oid_paths: list[str] | None = None, default_oids: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "collection_source": src, "collection_label": lbl, "collection_label_en": lbl_en, "template_linked": linked,
        "template_section": sec, "template_metric": metric, "oid_paths": list(oid_paths or ()),
        "default_oids": dict(default_oids or {}), "description": desc, "description_en": desc_en,
    }
_HW_OID_SUFFIXES = ("oid", "used_oid", "total_oid", "free_oid", "capacity_oid")
_IF_OPER_DEFAULT = {"if_oper_status_oid": "1.3.6.1.2.1.2.2.1.8"}
ALERT_METRIC_COLLECTION_BINDINGS: dict[str, dict[str, Any]] = {
    "cpu": _binding("snmp_template", "SNMP 硬件模板", "SNMP hardware template", True, "硬件指标 / CPU", "cpu", "只使用已在 SNMP 指标模板中应用的型号 CPU 定义；未应用模板时不采集该指标。", "Use only the applied model-template CPU definition; do not collect this metric before a template is applied.", [f"metric_definitions.cpu.{s}" for s in _HW_OID_SUFFIXES]),
    "memory": _binding("snmp_template", "SNMP 硬件模板", "SNMP hardware template", True, "硬件指标 / 内存", "memory", "只使用已在 SNMP 指标模板中应用的型号内存定义；比例计算方式由模板 mode 决定。", "Use only the applied model-template memory definition; the template mode controls the percentage formula.", [f"metric_definitions.memory.{s}" for s in _HW_OID_SUFFIXES]),
    "temperature_high": _binding("snmp_template", "SNMP 硬件模板", "SNMP hardware template", True, "硬件指标 / 设备温度", "temperature", "温度告警复用设备型号模板的 temperature OID 和单位，不在告警规则中另存 OID。", "Temperature alerts reuse the model template OID and unit; the alert rule stores no duplicate OID.", ["metric_definitions.temperature.oid"]),
    "fan_failure": _binding("snmp_template", "SNMP 硬件模板", "SNMP hardware template", True, "硬件指标 / 风扇状态", "fan", "风扇状态使用模板 status_code 语义；未支持/未知不会直接判定为故障。", "Fan state uses the template status_code semantics; unsupported or unknown is not treated as failure.", ["metric_definitions.fan.oid"]),
    "power_supply_failure": _binding("snmp_template", "SNMP 硬件模板", "SNMP hardware template", True, "硬件指标 / 电源状态", "power_supply", "电源状态使用模板 status_code 语义；告警规则不再维护独立 PSU OID。", "Power state uses the template status_code semantics; the rule does not maintain a separate PSU OID.", ["metric_definitions.power_supply.oid"]),
    "interface_util": _binding("snmp_template", "SNMP Exporter / VictoriaMetrics 接口指标", "SNMP Exporter / VictoriaMetrics interface metrics", True, "接口指标 / 流量与带宽", "interface", "基于 snmp_exporter 采集的 ifHCInOctets / ifHCOutOctets 与 ifHighSpeed 实时计算双向带宽利用率并评估告警。", "Evaluates bidirectional interface utilization from snmp_exporter metrics (or applied template Counter64/Counter32 and ifHighSpeed OIDs) in VictoriaMetrics.", ["IF-MIB::ifHCInOctets", "IF-MIB::ifHCOutOctets", "IF-MIB::ifHighSpeed"]),
    "interface_down": _binding("snmp", "SNMP IF-MIB 接口状态", "SNMP IF-MIB interface status", False, "IF-MIB 接口状态", "ifOperStatus", "按完整 IF-MIB 状态快照生成接口 DOWN 告警，并在接口恢复时关闭告警。", "Evaluates complete IF-MIB status snapshots for interface-down alerts and resolves them when interfaces recover.", ["IF-MIB::ifOperStatus"], _IF_OPER_DEFAULT),
    "interconnect_down": _binding("snmp", "SNMP IF-MIB 接口状态", "SNMP IF-MIB interface status", False, "IF-MIB 互联口状态", "ifOperStatus", "对拓扑中已发现的互联端口使用 IF-MIB 状态快照生成 DOWN/恢复告警。", "Evaluates IF-MIB snapshots for topology-identified interconnect ports and resolves alerts on recovery.", ["IF-MIB::ifOperStatus"], _IF_OPER_DEFAULT),
    "interface_flap": _binding("snmp", "SNMP IF-MIB 接口状态", "SNMP IF-MIB interface status", False, "IF-MIB 接口状态变化", "ifOperStatus", "根据连续 IF-MIB 快照统计 10 分钟内的 UP/DOWN 翻转，达到阈值后触发震荡告警。", "Counts UP/DOWN transitions across IF-MIB snapshots and alerts when the 10-minute flap threshold is reached.", ["IF-MIB::ifOperStatus"], _IF_OPER_DEFAULT),
    "interface_error_rate_high": _binding("snmp_template", "SNMP Exporter / VictoriaMetrics 接口指标", "SNMP Exporter / VictoriaMetrics interface metrics", True, "接口指标 / 错误率", "interface", "基于 snmp_exporter 采集的 ifInErrors / ifOutErrors 与包计数实时计算接口错包率并评估告警。", "Evaluates interface error rate from snmp_exporter metrics (or applied template error/packet OIDs) in VictoriaMetrics; no built-in OID fallback is used.", ["IF-MIB::ifInErrors", "IF-MIB::ifOutErrors", "IF-MIB::ifHCInUcastPkts", "IF-MIB::ifHCOutUcastPkts"]),
    "snmp_unreachable": _binding("snmp_probe", "SNMP 连通性探测", "SNMP reachability probe", False, "SNMP 连通性", "system", "这是 SNMP 探测告警，不属于硬件模板指标；使用标准 sysUpTime 作为可达性兜底探测。", "This is an SNMP probe alert, not a hardware-template metric; sysUpTime is used as the reachability fallback.", ["system.sysUpTime.0"], {"sys_uptime_oid": SYS_UPTIME}),
    "lldp_neighbor_lost": _binding("ssh_cli", "SSH/CLI 邻居发现", "SSH/CLI neighbor discovery", False, "LLDP 邻居发现", "lldp", "当前实现使用厂商 CLI 采集 LLDP 后比对拓扑链路，不从 SNMP 模板取 OID。", "The current implementation compares topology links from vendor CLI LLDP collection; it does not read an SNMP-template OID."),
    "bgp_neighbor_down": _binding("snmp", "SNMP 邻居会话状态", "SNMP neighbor session state", False, "BGP 邻居状态", "bgp", "使用设备通过 SNMP 提供的 BGP 邻居会话状态判定告警。", "Evaluates alerts using BGP peer session state exposed by the device over SNMP."),
    "ospf_neighbor_down": _binding("snmp_cli_fallback", "SNMP 优先，CLI 回退", "SNMP with CLI fallback", False, "OSPF 邻居状态", "ospf", "优先读取标准 OSPF-MIB 邻居表；SNMP 凭据、MIB 或完整表不可用时回退厂商 CLI。", "Reads the standard OSPF-MIB neighbor table first and falls back to vendor CLI when SNMP credentials, MIB support, or a complete table is unavailable."),
    "bfd_session_down": _binding("snmp", "SNMP 会话状态", "SNMP session state", False, "BFD 会话状态", "bfd", "使用标准或厂商 BFD MIB 的 SNMP 会话状态判定告警。", "Evaluates alerts using SNMP session state from the standard or vendor BFD MIB."),
    "ping_unreachable": _binding("icmp", "可达性综合探测 (SNMP/ICMP/TCP)", "Reachability probe (SNMP/ICMP/TCP)", False, "网络可达性", "icmp", "优先通过 SNMP sysUpTime 探活，失败后依次回退 ICMP Ping 与管理端口 TCP 建连，三者均不可达时判定设备离线。", "Probes SNMP sysUpTime first, then falls back to ICMP ping and TCP management port; marks device offline only when all fail."),
    **{m: _binding("host_agent", "宿主机采集", "Host agent", False, "宿主机资源", m, "宿主机指标由主机采集器提供，不使用网络设备 SNMP 模板。", "Host metrics come from the host collector, not the network-device SNMP template.") for m in ("host_cpu", "host_memory", "host_disk")},
    **{m: _binding("server_agent", "服务器采集", "Server agent", False, "服务器资源", m, "服务器指标由服务器采集器提供，不使用网络设备 SNMP 模板。", "Server metrics come from the server collector, not the network-device SNMP template.") for m in ("srv_cpu_load", "srv_cpu_util", "srv_iowait", "srv_mem_avail", "srv_swap", "srv_disk_util", "srv_disk_inode", "srv_io_latency", "srv_tcp_retrans", "srv_tcp_conns", "srv_process_health")},
}

def get_alert_metric_collection(metric_type: Any) -> dict[str, Any]:
    key = _clean_text(metric_type, 64).casefold()
    binding = ALERT_METRIC_COLLECTION_BINDINGS.get(key)
    if binding is None:
        return _binding("unknown", "未定义采集源", "Undefined collector", False, "", key, "该指标尚未定义采集源。", "No collector has been defined for this metric.")
    return json.loads(json.dumps(binding, ensure_ascii=False))

def list_alert_metric_collections() -> dict[str, dict[str, Any]]:
    return {k: get_alert_metric_collection(k) for k in sorted(ALERT_METRIC_COLLECTION_BINDINGS)}
_METRIC_ALLOWED_MODES = {
    "cpu": frozenset(("direct_percent", "used_total_percent", "used_free_percent", "counter_rate_percent")),
    "memory": frozenset(("direct_percent", "used_total_percent", "used_free_percent", "counter_rate_percent")),
    "storage": frozenset(("direct_percent", "used_total_percent", "used_free_percent", "counter_rate_percent")),
    "temperature": frozenset(("direct_value",)), "voltage": frozenset(("direct_value",)), "power": frozenset(("direct_value",)),
    "fan": frozenset(("status_code",)), "power_supply": frozenset(("status_code",)),
}
_PLATFORM_VENDOR_NAMES = {
    "cisco": "Cisco", "huawei": "Huawei", "h3c": "H3C", "comware": "H3C", "arista": "Arista",
    "juniper": "Juniper", "junos": "Juniper", "fortinet": "Fortinet", "fortios": "Fortinet",
    "ruijie": "Ruijie", "zte": "ZTE", "raisecom": "Raisecom", "瑞斯康达": "Raisecom", "maipu": "Maipu",
}
_SCOPE_SPLIT_RE = re.compile(r"[,;\n]+")

def _clean_text(value: Any, max_length: int = 256) -> str:
    return " ".join(str(value or "").strip().split())[:max_length]

def _row_value(row: Any, key: str, default: Any = None) -> Any:
    try:
        val = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if val is None else val

def _table_columns(conn, table: str) -> set[str]:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        return set()
    try:
        rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?", (table,)).fetchall()
        if rows:
            return {str(_row_value(r, "column_name", r[0])) for r in rows}
    except Exception:
        pass
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(_row_value(r, "name", r[1])) for r in rows}
    except Exception:
        return set()

def _profile_select_cols(conn) -> str:
    cols = _table_columns(conn, "snmp_metric_profiles")
    selected = [c for c in _PROFILE_COLUMNS if c in cols] if cols else list(_PROFILE_COLUMNS[:14])
    return ", ".join(selected)

def _fetch_profile_row(conn, profile_id: str) -> Any:
    return conn.execute(f"SELECT {_profile_select_cols(conn)} FROM snmp_metric_profiles WHERE id = ?", (profile_id,)).fetchone()

def normalize_model_key(value: Any) -> str:
    return _clean_text(value, 256).casefold()

def vendor_name_from_platform(platform: Any) -> str:
    pt = _clean_text(platform, 128).casefold().replace("-", "_")
    return next((name for tok, name in _PLATFORM_VENDOR_NAMES.items() if tok in pt), _clean_text(platform, 128))

def normalize_vendor_name(vendor: Any, platform: Any = "") -> str:
    display = _clean_text(vendor, 128) or vendor_name_from_platform(platform)
    return {"raisecom": "Raisecom", "瑞斯康达": "Raisecom", "瑞斯康达通信": "Raisecom"}.get(display.casefold(), display) or "Unknown"

def normalize_vendor_key(vendor: Any, platform: Any = "") -> str:
    return normalize_vendor_name(vendor, platform).casefold()

def normalize_platform_key(value: Any) -> str:
    tok = re.sub(r"[\s./-]+", "_", str(value or "").strip().casefold()).strip("_")
    return {"comware": "h3c_comware", "hp_comware": "h3c_comware_v5", "h3c_comware7": "h3c_comware_v7", "h3c_comware9": "h3c_comware_v9", "vrp": "huawei_vrp", "ios": "cisco_ios", "iosxe": "cisco_iosxe", "nxos": "cisco_nxos"}.get(tok, tok)

def _scope_list(value: Any, *, max_items: int = 128) -> list[str]:
    if value in (None, ""):
        return []
    raw = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = None
        raw = (parsed.get("include") or parsed.get("versions") or parsed.get("values") or []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else _SCOPE_SPLIT_RE.split(value))
    elif isinstance(value, Mapping):
        raw = value.get("include") or value.get("versions") or value.get("values") or []
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raw = [raw]
    result, seen = [], set()
    for item in raw:
        text = _clean_text(item, 160)
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            result.append(text)
    if len(result) > max_items:
        raise ValueError("compatibility scope has too many entries")
    return result

def _version_numbers(value: Any) -> tuple[int, ...]:
    return tuple(int(i) for i in re.findall(r"\d+", str(value or ""))[:6])

def _version_compare(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    w = max(len(left), len(right), 1)
    lv, rv = (*left, *(0,) * (w - len(left))), (*right, *(0,) * (w - len(right)))
    return (lv > rv) - (lv < rv)

def _glob_match(actual: str, selector: str) -> bool:
    return bool(re.fullmatch(re.escape(selector).replace(r"\*", ".*").replace(r"\?", "."), actual, re.IGNORECASE))

def _platform_scope_matches(actual: Any, selector: Any) -> bool:
    ak, sk = normalize_platform_key(actual), normalize_platform_key(selector)
    if sk in {"", "*", "any", "all"}:
        return True
    return bool(ak) and (_glob_match(ak, sk) or ak == sk or ak.startswith(f"{sk}_"))

def _model_scope_matches(actual: Any, selector: Any) -> bool:
    at, st = _clean_text(actual, 256).casefold(), _clean_text(selector, 256).casefold()
    if st in {"", "*", "any", "all"}:
        return True
    return bool(at) and (_glob_match(at, st) or at == st or at.startswith(f"{st}-") or at.startswith(f"{st} "))

def _version_scope_matches(actual: Any, selector: Any) -> bool:
    at, st = _clean_text(actual, 256).casefold(), _clean_text(selector, 256).casefold()
    if st in {"", "*", "any", "all"}:
        return True
    if not at:
        return False
    if _glob_match(at, st) or ("x" in st and _glob_match(at, st.replace("x", "*"))):
        return True
    ac, sc = re.sub(r"[^a-z0-9]+", "", at), re.sub(r"[^a-z0-9]+", "", st)
    if sc and sc in ac:
        return True
    fams = [t for t in ("comware", "vrp", "iosxe", "ios", "nxos", "asa") if t in sc]
    if fams and not any(t in ac for t in fams):
        return False
    m = re.search(r"(?:v|version|comware|vrp|ios(?:xe)?|nxos|asa)?\s*(\d+)", st)
    if m:
        maj = re.escape(m.group(1))
        return bool(re.search(rf"(?:^|[^a-z0-9])v?{maj}(?:$|[^0-9])", at) or re.search(rf"(?:v|version|comware|vrp|ios(?:xe)?|nxos|asa){maj}", ac))
    return False

def _device_platform_values(device: Mapping[str, Any]) -> list[str]:
    return [str(v).strip() for k in ("platform_code", "platform", "cli_platform", "platform_key") if str(v := device.get(k) or "").strip()]

def _device_version_values(device: Mapping[str, Any]) -> list[str]:
    return [str(v).strip() for k in ("software_version", "version", "os_version", "firmware_version") if str(v := device.get(k) or "").strip()]

def _profile_scope(row: Mapping[str, Any]) -> dict[str, Any]:
    platforms = _scope_list(_row_value(row, "platform_scope_json", "")) or _scope_list(_row_value(row, "platforms", "")) or _scope_list(_row_value(row, "platform_key", ""))
    model_pat = _clean_text(_row_value(row, "model_pattern", "") or _row_value(row, "model_name", "") or _row_value(row, "profile_model", "") or _row_value(row, "model", ""), 256)
    versions = _scope_list(_row_value(row, "software_version_scope_json", "")) or _scope_list(_row_value(row, "software_version_scope", "") or _row_value(row, "software_versions", ""))
    excluded = _scope_list(_row_value(row, "excluded_versions_json", "")) or _scope_list(_row_value(row, "excluded_versions", ""))
    try:
        priority = max(0, min(1000, int(_row_value(row, "scope_priority", _row_value(row, "priority", 0)) or 0)))
    except (TypeError, ValueError):
        priority = 0
    return {
        "platforms": [k for v in platforms if (k := normalize_platform_key(v))],
        "model_pattern": model_pat, "software_versions": versions,
        "min_version": _clean_text(_row_value(row, "min_version", ""), 128),
        "max_version": _clean_text(_row_value(row, "max_version", ""), 128),
        "excluded_versions": excluded, "priority": priority,
    }

def _profile_scope_from_payload(payload: Mapping[str, Any], existing: Any = None) -> dict[str, Any]:
    ex = existing if isinstance(existing, Mapping) or hasattr(existing, "keys") else {}
    sub = lambda *keys, default=None: next((payload.get(k) for k in keys if k in payload), default)
    pv = sub("platforms", "platform")
    if pv is None:
        pv = _row_value(ex, "platform_scope_json", "") or _row_value(ex, "platform_key", "")
    platforms = [k for v in _scope_list(pv) if (k := normalize_platform_key(v))]
    mp_raw = sub("model_pattern")
    model_pat = _clean_text(mp_raw if mp_raw is not None else _row_value(ex, "model_pattern", ""), 256) or _clean_text(payload.get("model") if payload.get("model") is not None else _row_value(ex, "model_name", ""), 256)
    vv = sub("software_version_scope", "software_versions", "version_scope")
    ev = sub("excluded_versions")
    pr = sub("scope_priority", "priority")
    try:
        priority = max(0, min(1000, int((_row_value(ex, "scope_priority", 0) if pr is None else pr) or 0)))
    except (TypeError, ValueError) as exc:
        raise ValueError("scope_priority must be an integer") from exc
    return {
        "platforms": platforms, "platform_key": platforms[0] if platforms else "", "model_pattern": model_pat,
        "software_versions": _scope_list(_row_value(ex, "software_version_scope_json", "") if vv is None else vv),
        "min_version": _clean_text(sub("min_version", default=_row_value(ex, "min_version", "")), 128),
        "max_version": _clean_text(sub("max_version", default=_row_value(ex, "max_version", "")), 128),
        "excluded_versions": _scope_list(_row_value(ex, "excluded_versions_json", "") if ev is None else ev),
        "scope_priority": priority,
    }

def _scope_column_values(scope: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "platform_key": scope["platform_key"], "platform_scope_json": _config_json(scope["platforms"]),
        "model_pattern": scope["model_pattern"], "software_version_scope_json": _config_json(scope["software_versions"]),
        "min_version": scope["min_version"], "max_version": scope["max_version"],
        "excluded_versions_json": _config_json(scope["excluded_versions"]), "scope_priority": scope["scope_priority"],
    }

def profile_scope_match(profile: Mapping[str, Any], device: Mapping[str, Any]) -> dict[str, Any]:
    pv = normalize_vendor_key(profile.get("profile_vendor") or profile.get("vendor") or profile.get("vendor_name") or profile.get("vendor_key"), "")
    dv = normalize_vendor_key(device.get("vendor") or device.get("vendor_name"), device.get("platform"))
    if pv and pv not in {"unknown", "generic"} and dv != pv:
        return {"matched": False, "score": -1, "reason": "vendor_mismatch", "vendor": False}
    scope = _profile_scope(profile)
    pvals = _device_platform_values(device)
    vvals = [*_device_version_values(device), *pvals]
    mval = str(device.get("model") or "").strip()
    if scope["platforms"] and pvals and not any(_platform_scope_matches(a, s) for a in pvals for s in scope["platforms"]):
        return {"matched": False, "score": -1, "reason": "platform_mismatch", "vendor": True}
    if scope["model_pattern"] and mval and not _model_scope_matches(mval, scope["model_pattern"]):
        return {"matched": False, "score": -1, "reason": "model_mismatch", "vendor": True}
    if scope["software_versions"] and vvals and not any(_version_scope_matches(a, s) for a in vvals for s in scope["software_versions"]):
        return {"matched": False, "score": -1, "reason": "version_mismatch", "vendor": True}
    if scope["min_version"] or scope["max_version"]:
        anums = next((_version_numbers(v) for v in vvals if _version_numbers(v)), ())
        if anums:
            if scope["min_version"] and _version_compare(anums, _version_numbers(scope["min_version"])) < 0:
                return {"matched": False, "score": -1, "reason": "version_below_minimum", "vendor": True}
            if scope["max_version"] and _version_compare(anums, _version_numbers(scope["max_version"])) > 0:
                return {"matched": False, "score": -1, "reason": "version_above_maximum", "vendor": True}
    if scope["excluded_versions"] and any(_version_scope_matches(a, s) for a in vvals for s in scope["excluded_versions"]):
        return {"matched": False, "score": -1, "reason": "version_excluded", "vendor": True}
    score = scope["priority"] * 1000
    if scope["platforms"]:
        score += 80 if pvals and any(normalize_platform_key(a) == s for a in pvals for s in scope["platforms"]) else 40
    if scope["model_pattern"]:
        pat = scope["model_pattern"].casefold()
        score += 80 if mval.casefold() == pat else (60 if "*" not in pat and "?" not in pat else 40)
    if scope["software_versions"]:
        score += 80 if any(_clean_text(a).casefold() == _clean_text(s).casefold() for a in vvals for s in scope["software_versions"]) else 45
    if scope["min_version"] or scope["max_version"]:
        score += 35
    return {"matched": True, "score": score, "reason": "matched", "vendor": True, "scope": scope}

def _safe_oid(value: Any) -> str:
    try:
        return normalize_metric_oid(value)
    except ValueError:
        return ""

def _number(value: Any, field: str) -> float:
    try:
        res = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a number") from exc
    if not math.isfinite(res):
        raise ValueError(f"{field} must be finite")
    return res

def _code_values(value: Any, field: str) -> list[int]:
    values = value if isinstance(value, (list, tuple, set)) else str(value or "").replace("，", ",").split(",")
    res: list[int] = []
    for raw in values:
        if not str(raw).strip():
            continue
        try:
            code = int(str(raw).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} must contain integer status codes") from exc
        if code not in res:
            res.append(code)
    return res

def _decode_config(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            dec = json.loads(value)
            return dict(dec) if isinstance(dec, Mapping) else {}
        except (TypeError, ValueError):
            return {}
    return {}

def normalize_metric_config(value: Any = None, legacy_oid: Any = "") -> dict[str, Any]:
    raw = _decode_config(value)
    if not raw and _clean_text(legacy_oid):
        raw = {"oid": legacy_oid, "mode": "direct_percent"}
    if not raw:
        return {}
    mode_raw = _clean_text(raw.get("mode") or raw.get("calculation") or raw.get("value_type"), 64).casefold()
    mode = {"gauge_percent": "direct_percent", "percent": "direct_percent", "value": "direct_value", "ratio": "used_total_percent", "counter_rate": "counter_rate_percent", "status": "status_code"}.get(mode_raw, mode_raw or "direct_percent")
    if mode not in SUPPORTED_METRIC_MODES:
        raise ValueError(f"mode must be one of: {', '.join(SUPPORTED_METRIC_MODES)}")
    aggregation = _clean_text(raw.get("aggregation") or "average", 32).casefold()
    if aggregation not in SUPPORTED_AGGREGATIONS:
        raise ValueError(f"aggregation must be one of: {', '.join(SUPPORTED_AGGREGATIONS)}")
    oids = {
        "oid": _safe_oid(raw.get("oid") or raw.get("source_oid") or legacy_oid),
        "used_oid": _safe_oid(raw.get("used_oid") or raw.get("oid")),
        "total_oid": _safe_oid(raw.get("total_oid")),
        "free_oid": _safe_oid(raw.get("free_oid")),
        "capacity_oid": _safe_oid(raw.get("capacity_oid")),
    }
    for field, sub in (("oid", raw.get("oid") or raw.get("source_oid") or legacy_oid), ("used_oid", raw.get("used_oid")), ("total_oid", raw.get("total_oid")), ("free_oid", raw.get("free_oid")), ("capacity_oid", raw.get("capacity_oid"))):
        if _clean_text(sub) and not oids[field]:
            raise ValueError(f"{field} must be a dotted decimal SNMP OID")
    scale, offset = _number(raw.get("scale", 1), "scale"), _number(raw.get("offset", 0), "offset")
    selector = _clean_text(raw.get("selector") or "", 128).strip(".")
    if scale <= 0:
        raise ValueError("scale must be greater than zero")
    counter_bits: int | None = None
    counter_unit = _clean_text(raw.get("counter_unit") or "bits", 32).casefold()
    status_ok, status_warn, status_fail = [], [], []
    if mode in {"direct_percent", "direct_value", "status_code"}:
        if not oids["oid"]:
            raise ValueError(f"{mode} requires oid")
        if raw.get("counter_bits") not in (None, ""):
            raise ValueError("counter_bits is only valid for counter_rate_percent")
        if mode == "status_code":
            status_ok = _code_values(raw.get("status_ok_values", raw.get("normal_values")), "status_ok_values")
            if not status_ok:
                raise ValueError("status_code requires at least one status_ok_values code")
            status_warn = _code_values(raw.get("status_warning_values", raw.get("warning_values")), "status_warning_values")
            status_fail = _code_values(raw.get("status_fail_values", raw.get("failure_values")), "status_fail_values")
    elif mode == "used_total_percent":
        if not oids["used_oid"] or not oids["total_oid"]:
            raise ValueError("used_total_percent requires used_oid and total_oid")
    elif mode == "used_free_percent":
        if not oids["used_oid"] or not oids["free_oid"]:
            raise ValueError("used_free_percent requires used_oid and free_oid")
    elif mode == "counter_rate_percent":
        if not oids["oid"]:
            raise ValueError("counter_rate_percent requires oid")
        if not oids["capacity_oid"]:
            raise ValueError("counter_rate_percent requires capacity_oid")
        counter_bits = validate_counter_bits(raw.get("counter_bits"))
        if counter_unit not in SUPPORTED_COUNTER_UNITS:
            raise ValueError(f"counter_unit must be one of: {', '.join(SUPPORTED_COUNTER_UNITS)}")
    default_unit = "%" if mode in {"direct_percent", "used_total_percent", "used_free_percent", "counter_rate_percent"} else ("bool" if mode == "status_code" else "")
    return {
        "mode": mode, **oids, "counter_bits": counter_bits,
        "counter_unit": counter_unit if mode == "counter_rate_percent" else "",
        "status_ok_values": status_ok, "status_warning_values": status_warn, "status_fail_values": status_fail,
        "unit": _clean_text(raw.get("unit") or default_unit, 32),
        "aggregation": aggregation, "selector": selector, "scale": scale, "offset": offset,
    }

def metric_config_hash(config: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(dict(config), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()[:32]

def _config_json(config: Any) -> str:
    return json.dumps(dict(config) if isinstance(config, Mapping) else config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def _validate_metric_mode(metric_key: str, config: dict[str, Any]) -> None:
    allowed = _METRIC_ALLOWED_MODES.get(metric_key)
    if allowed and config.get("mode") not in allowed:
        raise ValueError(f"{metric_key}: mode must be one of: {', '.join(sorted(allowed))}")

def _profile_metric_definitions(row: Any) -> dict[str, dict[str, Any]]:
    defs: dict[str, dict[str, Any]] = {}
    for mk, raw_cfg in _decode_config(_row_value(row, "metric_definitions_json", "")).items():
        key = _clean_text(mk, 64).casefold()
        if not key:
            continue
        try:
            cfg = normalize_metric_config(raw_cfg)
            _validate_metric_mode(key, cfg)
            if cfg:
                defs[key] = cfg
        except ValueError:
            continue
    for metric in ("cpu", "memory"):
        if metric in defs:
            continue
        try:
            cfg = normalize_metric_config(_row_value(row, f"{metric}_config_json", ""), _row_value(row, f"{metric}_oid", ""))
            _validate_metric_mode(metric, cfg)
            if cfg:
                defs[metric] = cfg
        except ValueError:
            continue
    return defs

def _profile_metric_config(row: Any, metric: str) -> dict[str, Any]:
    return _profile_metric_definitions(row).get(metric, {})

def profile_metric_config(row: Any, metric: str) -> dict[str, Any]:
    mk = _clean_text(metric, 64).casefold()
    if not mk:
        raise ValueError("metric must not be empty")
    return _profile_metric_config(row, mk)

def profile_metric_definitions(row: Any) -> dict[str, dict[str, Any]]:
    return _profile_metric_definitions(row)

def validate_metric_definitions(payload: Mapping[str, Any], *, allow_empty: bool = False) -> dict[str, dict[str, Any]]:
    return _validated_profile_values(payload, allow_empty=allow_empty)

def _profile_interface_config(row: Any) -> dict[str, Any]:
    raw = _decode_config(_row_value(row, 'interface_config_json', ''))
    if not raw:
        return {}
    try:
        norm = normalize_interface_config(raw)
        return norm if norm.get('enabled', True) else {}
    except ValueError:
        return {}

def profile_interface_config(row: Any) -> dict[str, Any]:
    return _profile_interface_config(row)

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def invalidate_metric_profile_cache() -> None:
    global _profile_cache, _profile_cache_expires_at
    with _profile_cache_lock:
        _profile_cache, _profile_cache_expires_at = None, 0.0

def _load_profile_cache() -> dict[str, dict[str, Any]]:
    global _profile_cache, _profile_cache_expires_at
    now = time.monotonic()
    with _profile_cache_lock:
        if _profile_cache is not None and now < _profile_cache_expires_at:
            return _profile_cache
        profiles: dict[str, dict[str, Any]] = {}
        conn = get_db_connection()
        try:
            rows = conn.execute(f"SELECT {_profile_select_cols(conn)} FROM snmp_metric_profiles").fetchall()
            for row in rows:
                pid = str(_row_value(row, "id", ""))
                if not pid:
                    continue
                hw_defs, if_def = _profile_metric_definitions(row), _profile_interface_config(row)
                hw_st = str(_row_value(row, 'verification_status', 'unverified') or 'unverified').casefold()
                if_st = str(_row_value(row, 'interface_verification_status', 'unverified') or 'unverified').casefold()
                profiles[pid] = {
                    "profile_id": pid, "metrics": {} if hw_st == 'failed' else hw_defs, "interface": {} if if_st == 'failed' else if_def,
                    "profile_vendor": str(_row_value(row, "vendor_name", "") or ""), "profile_model": str(_row_value(row, "model_name", "") or ""),
                    "template_name": str(_row_value(row, "template_name", "") or ""), "source": str(_row_value(row, "source", "legacy") or "legacy"),
                    "official_preset_id": str(_row_value(row, "official_preset_id", "") or ""), "profile_status": hw_st,
                    "interface_profile_status": if_st, "configured": bool(hw_defs), "interface_configured": bool(if_def),
                    **_profile_scope(dict(row)),
                }
        except Exception:
            profiles = {}
        finally:
            conn.close()
        _profile_cache, _profile_cache_expires_at = profiles, time.monotonic() + _PROFILE_CACHE_TTL
        return profiles

def resolve_metric_profiles(device: Mapping[str, Any], *, allow_auto: bool = False) -> dict[str, Any]:
    metrics, sources, interface, profile = {}, {}, {}, {}
    has_explicit = "snmp_metric_profile_id" in device
    profile_id = str(device.get("snmp_metric_profile_id") or "").strip()
    cand_res: dict[str, Any] = {"status": "not_requested", "reason": "explicit_binding_required"}
    if profile_id:
        profile = _load_profile_cache().get(profile_id, {})
        cand_res = resolve_metric_profile_candidate(device)
    elif allow_auto:
        cand_res = resolve_metric_profile_candidate(device)
        if cand_res.get("status") == "matched":
            profile_id, profile = str(cand_res.get("profile_id") or ""), cand_res.get("profile") or {}
    elif not has_explicit:
        dv, dm = normalize_vendor_key(device.get("vendor"), device.get("platform")), normalize_model_key(device.get("model"))
        for cand in _load_profile_cache().values():
            if normalize_vendor_key(cand.get("profile_vendor"), "") == dv and normalize_model_key(cand.get("profile_model")) == dm:
                profile, profile_id = cand, str(cand.get("profile_id") or "")
                break
    if profile_id and not profile:
        profile = _load_profile_cache().get(profile_id, {})
    compat = profile_scope_match(profile, device) if profile else {"matched": False, "reason": "profile_not_found", "score": -1}
    usable = str(profile.get("profile_status") or "").casefold() in {"tested", "published", "verified", "passed", "approved"}
    compatible = bool(profile) and bool(compat.get("matched")) and usable
    eff = profile if compatible else {}
    for m, cfg in (eff.get("metrics") or {}).items():
        if cfg:
            metrics[m], sources[m] = dict(cfg), "snmp_template"
    if eff.get('interface'):
        interface = dict(eff['interface'])
    tpl_applied = bool(profile_id and (eff.get("configured") or eff.get("interface_configured")))
    return {
        "profile_id": profile_id, "metrics": metrics, "sources": sources,
        "metric_sources": {m: sources.get(m, "template_not_applied") for m in HEALTH_METRIC_KEYS},
        "metric_keys": sorted(m for m, c in metrics.items() if c),
        "profile_vendor": str(eff.get("profile_vendor") or profile.get("profile_vendor") or ""),
        "profile_model": str(eff.get("profile_model") or profile.get("profile_model") or ""),
        "template_name": str(eff.get("template_name") or profile.get("template_name") or ""),
        "template_source": str(eff.get("source") or profile.get("source") or "none"),
        "official_preset_id": str(eff.get("official_preset_id") or profile.get("official_preset_id") or ""),
        "profile_status": str(eff.get("profile_status") or ("unverified" if profile and not usable else "incompatible" if profile and not compatible else "none")),
        "interface_profile_status": str(eff.get("interface_profile_status") or ("incompatible" if profile and not compatible else "none")),
        "profile_binding_status": "matched" if compatible else ("unverified" if profile and not usable else "incompatible" if profile else str(cand_res.get("status") or "none")),
        "profile_match_reason": str(compat.get("reason") or cand_res.get("reason") or ""),
        "profile_match_score": int(compat.get("score") or cand_res.get("score") or 0),
        "profile_scope": _profile_scope(eff or profile) if (eff or profile) else {},
        "candidate_profiles": cand_res.get("candidates") or [],
        "profile_source": "snmp_template" if tpl_applied else "template_not_applied",
        "interface": interface, "interface_source": "snmp_template" if interface else "template_not_applied",
        "template_applied": tpl_applied, "template_required": True,
    }

def resolve_health_metric_profiles(device: Mapping[str, Any]) -> dict[str, Any]:
    res = resolve_metric_profiles(device)
    hm = {m: c for m, c in (res.get("metrics") or {}).items() if m in HEALTH_METRIC_KEYS and c}
    res.update({
        "metrics": hm, "metric_keys": sorted(hm),
        "metric_sources": {m: (res.get("sources") or {}).get(m, "template_not_applied") for m in HEALTH_METRIC_KEYS},
        "profile_source": "snmp_template" if res.get("template_applied") else "template_not_applied",
        "collection_mode": "health_only",
    })
    return res

def _empty_snmp_profile_annotation() -> dict[str, Any]:
    return {
        "id": None, "vendor": None, "model": None, "name": None, "status": "none", "source": "template_not_applied",
        "template_source": "none", "official_preset_id": None, "metric_keys": [],
        "metric_sources": {m: "template_not_applied" for m in HEALTH_METRIC_KEYS},
        "interface_source": "template_not_applied", "interface_status": "none", "binding_status": "none",
        "match_reason": "", "match_score": 0, "scope": {}, "collection_mode": "health_only",
    }

def annotate_devices_with_snmp_profile(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for device in devices:
        item = dict(device)
        try:
            r = resolve_health_metric_profiles(item)
            item["snmp_metric_profile"] = {
                "id": r.get("profile_id") or None, "vendor": r.get("profile_vendor") or None, "model": r.get("profile_model") or None,
                "name": r.get("template_name") or None, "status": r.get("profile_status") or "none",
                "source": r.get("profile_source") or "template_not_applied", "template_source": r.get("template_source") or "none",
                "official_preset_id": r.get("official_preset_id") or None, "metric_keys": r.get("metric_keys") or [],
                "metric_sources": r.get("metric_sources") or {}, "interface_source": r.get("interface_source") or "template_not_applied",
                "interface_status": r.get("interface_profile_status") or "none", "binding_status": r.get("profile_binding_status") or "none",
                "match_reason": r.get("profile_match_reason") or "", "match_score": r.get("profile_match_score") or 0,
                "scope": r.get("profile_scope") or {}, "collection_mode": r.get("collection_mode") or "health_only",
            }
        except Exception:
            item["snmp_metric_profile"] = _empty_snmp_profile_annotation()
        enriched.append(item)
    return enriched

def resolve_metric_oids(device: Mapping[str, Any]) -> dict[str, str]:
    metrics = resolve_metric_profiles(device).get("metrics") or {}
    return {"cpu": str((metrics.get("cpu") or {}).get("oid") or ""), "memory": str((metrics.get("memory") or {}).get("oid") or "")}

def _profile_to_dict(row: Any) -> dict[str, Any]:
    defs, if_cfg = _profile_metric_definitions(row), _profile_interface_config(row)
    cpu_cfg, mem_cfg = defs.get("cpu", {}), defs.get("memory", {})
    vendor, model = str(_row_value(row, "vendor_name", "") or ""), str(_row_value(row, "model_name", "") or "")
    tpl_name = str(_row_value(row, "template_name", "") or "").strip()
    src = str(_row_value(row, "source", "custom") or "custom").strip().casefold()
    src = src if src in {"official", "custom", "legacy", "inventory"} else "custom"
    scope = _profile_scope(row)
    p0 = scope["platforms"][0] if scope["platforms"] else ""
    return {
        "profile_id": str(_row_value(row, "id", "")), "vendor": vendor, "model": model,
        "template_name": tpl_name or " / ".join(p for p in (vendor, model) if p), "source": src,
        "official_preset_id": str(_row_value(row, "official_preset_id", "") or ""),
        "cpu_oid": str(cpu_cfg.get("oid") or ""), "memory_oid": str(mem_cfg.get("oid") or ""),
        "cpu_config": cpu_cfg, "memory_config": mem_cfg, "metric_definitions": defs, "metric_keys": sorted(defs),
        "configured": bool(defs), "verification_status": str(_row_value(row, "verification_status", "unverified") or "unverified"),
        "interface_config": if_cfg, "interface_configured": bool(if_cfg),
        "interface_verification_status": str(_row_value(row, "interface_verification_status", "unverified") or "unverified"),
        "interface_last_test_at": _row_value(row, "interface_last_test_at"),
        "interface_last_test_device_id": str(_row_value(row, "interface_last_test_device_id", "") or ""),
        "interface_last_test_message": str(_row_value(row, "interface_last_test_message", "") or ""),
        "last_test_at": _row_value(row, "last_test_at"),
        "last_test_device_id": str(_row_value(row, "last_test_device_id", "") or ""),
        "last_test_message": str(_row_value(row, "last_test_message", "") or ""),
        "updated_at": _row_value(row, "updated_at"), "updated_by": str(_row_value(row, "updated_by", "") or ""),
        "platform": p0, "platform_key": p0, "platforms": scope["platforms"], "model_pattern": scope["model_pattern"],
        "software_version_scope": scope["software_versions"], "min_version": scope["min_version"], "max_version": scope["max_version"],
        "excluded_versions": scope["excluded_versions"], "scope_priority": scope["priority"],
        "bound_device_count": 0, "unbound_device_count": 0,
    }

def resolve_metric_profile_candidate(device: Mapping[str, Any]) -> dict[str, Any]:
    explicit_id = str(device.get("snmp_metric_profile_id") or "").strip()
    profiles = _load_profile_cache()
    if explicit_id:
        prof = profiles.get(explicit_id)
        if not prof:
            return {"status": "missing", "profile_id": explicit_id, "profile": None, "candidates": [], "reason": "profile_not_found"}
        compat = profile_scope_match(prof, device)
        return {
            "status": "matched" if compat.get("matched") else "incompatible", "profile_id": explicit_id, "profile": prof,
            "candidates": [{"profile_id": explicit_id, "score": compat.get("score", -1), "reason": compat.get("reason")}],
            "reason": compat.get("reason", "matched"), "score": compat.get("score", -1),
        }
    cands = []
    for pid, prof in profiles.items():
        compat = profile_scope_match(prof, device)
        if compat.get("matched"):
            cands.append({"profile_id": pid, "score": int(compat.get("score") or 0), "reason": str(compat.get("reason") or "matched"), "profile": prof})
    cands.sort(key=lambda i: (-int(i["score"]), str(i["profile_id"])))
    if not cands:
        return {"status": "no_match", "profile_id": "", "profile": None, "candidates": [], "reason": "no_match"}
    top_score = int(cands[0]["score"])
    public_cands = [{k: v for k, v in item.items() if k != "profile"} for item in cands[:20]]
    if sum(1 for i in cands if int(i["score"]) == top_score) > 1:
        return {"status": "ambiguous", "profile_id": "", "profile": None, "candidates": public_cands, "reason": "ambiguous_match", "score": top_score}
    sel = cands[0]
    return {"status": "matched", "profile_id": str(sel["profile_id"]), "profile": sel["profile"], "candidates": public_cands, "reason": str(sel.get("reason") or "matched"), "score": top_score}

def _collector_status(configured: bool, verification_status: Any, matched_device_count: int) -> str:
    if not configured:
        return "template_required"
    if matched_device_count <= 0:
        return "no_matching_device"
    return "blocked_failed" if str(verification_status or "unverified").casefold() == "failed" else "active"

def _combined_collector_status(configured: bool, hw_ver: Any, if_configured: bool, if_ver: Any, count: int) -> tuple[str, str, str]:
    hw_st, if_st = _collector_status(configured, hw_ver, count), _collector_status(if_configured, if_ver, count)
    overall = "active" if (hw_st == "active" or if_st == "active") else (hw_st if configured else (if_st if if_configured else "template_required"))
    return overall, hw_st, if_st

def _collect_model_metric_profiles(conn, search: str = "") -> list[dict[str, Any]]:
    dev_rows = conn.execute(
        f"SELECT id, hostname, ip_address, vendor, platform, model, version, os_version, firmware_version, status, snmp_metric_profile_id "
        f"FROM devices WHERE COALESCE(TRIM(model), '') <> '' {_DEVICE_ORDER_SQL}"
    ).fetchall()
    inventory: dict[tuple[str, str], dict[str, Any]] = {}
    devs_by_prof: dict[str, list[dict[str, Any]]] = {}
    all_devs = [dict(r) for r in dev_rows]
    for dev in all_devs:
        vendor, model = normalize_vendor_name(dev.get("vendor"), dev.get("platform")), _clean_text(dev.get("model"))
        ent = inventory.setdefault((vendor.casefold(), normalize_model_key(model)), {"vendor": vendor, "model": model, "devices": [], "platforms": []})
        ent["devices"].append(dev)
        plat = _clean_text(dev.get("platform"), 128)
        if plat and plat not in ent["platforms"]:
            ent["platforms"].append(plat)
        if (pid := str(dev.get("snmp_metric_profile_id") or "").strip()):
            devs_by_prof.setdefault(pid, []).append(dev)
    def _sample(devs: list[dict[str, Any]]) -> dict[str, Any]:
        if not devs:
            return {"sample_device_id": None, "sample_device_ip": None, "sample_device_status": None}
        d = devs[0]
        return {"sample_device_id": str(d.get("id") or "") or None, "sample_device_ip": str(d.get("ip_address") or "") or None, "sample_device_status": str(d.get("status") or "") or None}
    items, saved_ids = [], set()
    for row in conn.execute(f"SELECT {_profile_select_cols(conn)} FROM snmp_metric_profiles ORDER BY vendor_name, model_name, id").fetchall():
        prof = _profile_to_dict(row)
        pid = str(prof.get("profile_id") or "")
        saved_ids.add((str(_row_value(row, "vendor_key", "") or "").casefold() or normalize_vendor_key(prof.get("vendor"), ""), str(_row_value(row, "model_key", "") or "") or normalize_model_key(prof.get("model"))))
        bound = devs_by_prof.get(pid, [])
        scoped = [d for d in all_devs if profile_scope_match(prof, d).get("matched")]
        plats = set(prof.get("platforms") or []) | {str(d.get("platform") or "").strip() for d in scoped if str(d.get("platform") or "").strip()}
        unbound = [d for d in scoped if not str(d.get("snmp_metric_profile_id") or "").strip()]
        prof.update({
            "device_count": len(bound), "bound_device_count": len(bound), "inventory_device_count": len(scoped),
            "unbound_device_count": len(unbound), "matched_device_count": len(bound), **_sample(bound or scoped), "platforms": sorted(plats),
        })
        items.append(prof)
    for id_key, ent in inventory.items():
        if id_key in saved_ids:
            continue
        devs = ent["devices"]
        items.append({
            "profile_id": None, "vendor": ent["vendor"], "model": ent["model"],
            "template_name": " / ".join(p for p in (ent["vendor"], ent["model"]) if p), "source": "inventory",
            "official_preset_id": "", "cpu_oid": "", "memory_oid": "", "cpu_config": {}, "memory_config": {},
            "metric_definitions": {}, "metric_keys": [], "configured": False, "verification_status": "unverified",
            "interface_config": {}, "interface_configured": False, "interface_verification_status": "unverified",
            "interface_last_test_at": None, "interface_last_test_device_id": "", "interface_last_test_message": "",
            "last_test_at": None, "last_test_device_id": "", "last_test_message": "",
            "device_count": len(devs), "bound_device_count": 0, "inventory_device_count": len(devs),
            "unbound_device_count": len(devs), "matched_device_count": 0, **_sample(devs),
            "platforms": sorted(ent["platforms"]), "model_pattern": ent["model"],
            "software_version_scope": [], "min_version": "", "max_version": "", "excluded_versions": [],
            "scope_priority": 0, "updated_at": None, "updated_by": "",
        })
    q = _clean_text(search, 128).casefold()
    if q:
        items = [
            it for it in items
            if any(q in str(it.get(k) or "").casefold() for k in ("vendor", "model", "template_name", "source", "model_pattern"))
            or any(q in str(p).casefold() for p in it.get("platforms", []))
            or any(q in str(v).casefold() for v in it.get("software_version_scope", []))
        ]
    for it in items:
        it["platforms"] = sorted(it.get("platforms", []))
        cnt = int(it.get("bound_device_count") or 0)
        it["matched_device_count"] = cnt
        overall, hw_st, if_st = _combined_collector_status(bool(it.get("configured")), it.get("verification_status"), bool(it.get("interface_configured")), it.get("interface_verification_status"), cnt)
        it.update({
            "interface_collector_status": if_st, "hardware_collector_status": hw_st, "collector_status": overall,
            "profile_applied_device_count": cnt if overall == "active" else 0,
            "blocked_device_count": cnt if overall in {"blocked_unverified", "blocked_failed"} else 0,
        })
    return sorted(items, key=lambda i: (str(i.get("vendor") or "").casefold(), str(i.get("model") or "").casefold(), str(i.get("template_name") or "").casefold()))

def list_model_metric_profiles(conn, search: str = "") -> list[dict[str, Any]]:
    return _collect_model_metric_profiles(conn, search)

def list_model_metric_profiles_page(conn, search: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
    ps = max(1, min(100, int(page_size)))
    items = _collect_model_metric_profiles(conn, search)
    total = len(items)
    total_pages = max(1, math.ceil(total / ps))
    p = min(max(1, int(page)), total_pages)
    off = (p - 1) * ps
    return {"items": items[off:off + ps], "total": total, "page": p, "page_size": ps, "total_pages": total_pages}

def get_model_metric_profile_mapping(conn, profile_id: str) -> dict[str, Any]:
    row = _fetch_profile_row(conn, profile_id)
    if not row:
        raise ValueError("Model metric profile not found")
    vkey, mkey, mname = str(_row_value(row, "vendor_key", "")), str(_row_value(row, "model_key", "")), _row_value(row, "model_name", "")
    explicit = "snmp_metric_profile_id" in _table_columns(conn, "devices")
    if explicit:
        dev_rows = conn.execute(f"SELECT id, hostname, ip_address, vendor, platform, model, status, snmp_metric_profile_id FROM devices WHERE snmp_metric_profile_id = ? {_DEVICE_ORDER_SQL}", (profile_id,)).fetchall()
        inv_rows = conn.execute("SELECT id, vendor, platform, model, snmp_metric_profile_id FROM devices WHERE LOWER(TRIM(COALESCE(model, ''))) = LOWER(TRIM(?))", (mname,)).fetchall()
    else:
        dev_rows = conn.execute(f"SELECT id, hostname, ip_address, vendor, platform, model, status, snmp_cpu_oid, snmp_memory_oid FROM devices WHERE LOWER(TRIM(COALESCE(model, ''))) = LOWER(TRIM(?)) {_DEVICE_ORDER_SQL}", (mname,)).fetchall()
        inv_rows = dev_rows
    defs, if_cfg = _profile_metric_definitions(row), _profile_interface_config(row)
    other_vendor = sum(1 for r in inv_rows if normalize_vendor_key(dict(r).get("vendor"), dict(r).get("platform")) != vkey)
    matching = []
    for r in dev_rows:
        d = dict(r)
        if not explicit and (normalize_model_key(d.get("model")) != mkey or normalize_vendor_key(d.get("vendor"), d.get("platform")) != vkey):
            continue
        matching.append({
            "device_id": str(d.get("id") or ""), "hostname": str(d.get("hostname") or d.get("ip_address") or d.get("id") or ""),
            "ip_address": str(d.get("ip_address") or ""), "status": str(d.get("status") or "unknown"),
            "vendor": str(d.get("vendor") or ""), "model": str(d.get("model") or ""), "profile_id": profile_id,
            "cpu_source": "snmp_template" if "cpu" in defs else "template_not_applied",
            "memory_source": "snmp_template" if "memory" in defs else "template_not_applied",
        })
    status = str(_row_value(row, "verification_status", "unverified") or "unverified")
    if_status = str(_row_value(row, "interface_verification_status", "unverified") or "unverified")
    overall, hw_st, if_st = _combined_collector_status(bool(defs), status, bool(if_cfg), if_status, len(matching))
    return {
        "profile_id": profile_id, "vendor": str(_row_value(row, "vendor_name", "")), "model": str(mname),
        "template_name": str(_row_value(row, "template_name", "") or ""), "source": str(_row_value(row, "source", "custom") or "custom"),
        "official_preset_id": str(_row_value(row, "official_preset_id", "") or ""),
        "verification_status": status, "collector_status": overall, "hardware_collector_status": hw_st,
        "interface_verification_status": if_status, "interface_collector_status": if_st,
        "interface_configured": bool(if_cfg), "interface_config": if_cfg,
        "matched_device_count": len(matching), "bound_device_count": len(matching), "inventory_device_count": len(inv_rows),
        "unbound_device_count": sum(1 for r in inv_rows if not explicit or not str(_row_value(r, "snmp_metric_profile_id", "") or "").strip()),
        "profile_applied_device_count": len(matching) if overall == "active" else 0,
        "blocked_device_count": len(matching) if overall in {"blocked_unverified", "blocked_failed"} else 0,
        "cpu_device_override_count": 0, "memory_device_override_count": 0, "metric_keys": sorted(defs),
        "same_model_other_vendor_count": other_vendor,
        "sample_device_id": matching[0]["device_id"] if matching else None,
        "sample_device_status": matching[0]["status"] if matching else None,
        "devices": matching[:100], "truncated": len(matching) > 100,
    }

def _validated_profile_values(payload: Mapping[str, Any], *, allow_empty: bool = False) -> dict[str, dict[str, Any]]:
    sub = payload.get("metric_definitions")
    if not isinstance(sub, Mapping):
        sub = payload.get("metrics")
    if not isinstance(sub, Mapping):
        sub = {"cpu": payload.get("cpu_config") or payload.get("cpu_oid"), "memory": payload.get("memory_config") or payload.get("memory_oid")}
    defs: dict[str, dict[str, Any]] = {}
    for rk, rc in sub.items():
        mk = _clean_text(rk, 64).casefold()
        if not mk:
            continue
        try:
            cfg = normalize_metric_config(rc)
        except ValueError as exc:
            raise ValueError(f"{mk}: {exc}") from exc
        _validate_metric_mode(mk, cfg)
        if cfg:
            defs[mk] = cfg
    if not defs and not allow_empty:
        raise ValueError("at least one hardware metric definition is required")
    return defs

def _validated_interface_values(payload: Mapping[str, Any]) -> dict[str, Any]:
    sub = payload.get('interface_config') if payload.get('interface_config') is not None else payload.get('interface')
    if sub in (None, ''):
        return {}
    try:
        norm = normalize_interface_config(sub)
    except ValueError as exc:
        raise ValueError(f'interface_config: {exc}') from exc
    return norm if norm and norm.get('enabled', True) else {}

def _profile_identity(conn, payload: Mapping[str, Any], existing: Any = None) -> tuple[str, str, str, str]:
    vendor = normalize_vendor_name(payload.get("vendor") if payload.get("vendor") is not None else _row_value(existing, "vendor_name", ""), payload.get("platform") if payload.get("platform") is not None else "")
    model = _clean_text(payload.get("model") if payload.get("model") is not None else _row_value(existing, "model_name", ""))
    if not model:
        raise ValueError("model is required")
    return vendor, model, vendor.casefold(), normalize_model_key(model)

def _normalized_binding_ids(device_ids: Any) -> list[str]:
    if isinstance(device_ids, str):
        raw_ids = [device_ids]
    elif isinstance(device_ids, (list, tuple, set, frozenset)):
        raw_ids = list(device_ids)
    else:
        raise ValueError("device_ids must be a non-empty list")
    norm = list(dict.fromkeys(d for r in raw_ids if (d := _clean_text(r, 128))))
    if not norm:
        raise ValueError("at least one device_id is required")
    return norm

def list_model_metric_profile_devices(conn, profile_id: str) -> list[dict[str, Any]]:
    pid = _clean_text(profile_id, 128)
    if not conn.execute("SELECT id FROM snmp_metric_profiles WHERE id = ?", (pid,)).fetchone():
        raise ValueError("Model metric profile not found")
    cols = _table_columns(conn, "devices")
    fields = [f if f in cols else f"'' AS {f}" for f in ("id", "hostname", "ip_address", "vendor", "platform", "model", "version", "os_version", "firmware_version", "status", "snmp_metric_profile_id")]
    rows = conn.execute(f"SELECT {', '.join(fields)} FROM devices WHERE snmp_metric_profile_id = ? {_DEVICE_ORDER_SQL}", (pid,)).fetchall()
    return [{
        "device_id": str(_row_value(r, "id", "") or ""), "hostname": str(_row_value(r, "hostname", "") or ""),
        "ip_address": str(_row_value(r, "ip_address", "") or ""), "vendor": str(_row_value(r, "vendor", "") or ""),
        "platform": str(_row_value(r, "platform", "") or ""), "model": str(_row_value(r, "model", "") or ""),
        "version": str(_row_value(r, "version", "") or _row_value(r, "os_version", "") or _row_value(r, "firmware_version", "") or ""),
        "status": str(_row_value(r, "status", "unknown") or "unknown"), "profile_id": pid,
    } for r in rows]

def _binding_response(conn, profile_row: Any, pid: str) -> dict[str, Any]:
    invalidate_metric_profile_cache()
    devs = list_model_metric_profile_devices(conn, pid)
    return {**_profile_to_dict(profile_row), "bound_device_count": len(devs), "device_count": len(devs), "devices": devs}

def bind_model_metric_profile(conn, profile_id: str, device_ids: Any) -> dict[str, Any]:
    pid = _clean_text(profile_id, 128)
    prof_row = _fetch_profile_row(conn, pid)
    if not prof_row:
        raise ValueError("Model metric profile not found")
    dev_ids = _normalized_binding_ids(device_ids)
    ph = ", ".join("?" for _ in dev_ids)
    cols = _table_columns(conn, "devices")
    sel = [f if f in cols else f"'' AS {f}" for f in ("id", "vendor", "platform", "model", "version", "os_version", "firmware_version")]
    rows = conn.execute(f"SELECT {', '.join(sel)} FROM devices WHERE id IN ({ph})", tuple(dev_ids)).fetchall()
    found = {str(_row_value(r, "id", "") or "") for r in rows}
    if (missing := [d for d in dev_ids if d not in found]):
        raise ValueError(f"Device not found: {', '.join(missing[:5])}")
    pv = _profile_to_dict(prof_row)
    if (incompat := [str(_row_value(r, "id", "") or "") for r in rows if not profile_scope_match(pv, dict(r)).get("matched")]):
        raise ValueError("Device identity is incompatible with this template: " + ", ".join(incompat[:5]))
    conn.execute(f"UPDATE devices SET snmp_metric_profile_id = ? WHERE id IN ({ph})", (pid, *dev_ids))
    return _binding_response(conn, prof_row, pid)

def unbind_model_metric_profile(conn, profile_id: str, device_ids: Any) -> dict[str, Any]:
    pid = _clean_text(profile_id, 128)
    prof_row = _fetch_profile_row(conn, pid)
    if not prof_row:
        raise ValueError("Model metric profile not found")
    dev_ids = _normalized_binding_ids(device_ids)
    ph = ", ".join("?" for _ in dev_ids)
    rows = conn.execute(f"SELECT id, snmp_metric_profile_id FROM devices WHERE id IN ({ph})", tuple(dev_ids)).fetchall()
    by_id = {str(_row_value(r, "id", "") or ""): str(_row_value(r, "snmp_metric_profile_id", "") or "") for r in rows}
    if (missing := [d for d in dev_ids if d not in by_id]):
        raise ValueError(f"Device not found: {', '.join(missing[:5])}")
    if (not_bound := [d for d in dev_ids if by_id.get(d) != pid]):
        raise ValueError(f"Device is not bound to this template: {', '.join(not_bound[:5])}")
    conn.execute(f"UPDATE devices SET snmp_metric_profile_id = '' WHERE id IN ({ph})", tuple(dev_ids))
    return _binding_response(conn, prof_row, pid)

def create_model_metric_profile(conn, payload: Mapping[str, Any], updated_by: str = "", *, source: str = "custom", official_preset_id: str = "") -> dict[str, Any]:
    vendor, model, vkey, mkey = _profile_identity(conn, payload)
    if_cfg = _validated_interface_values(payload)
    defs = _validated_profile_values(payload, allow_empty=bool(if_cfg))
    if not defs and not if_cfg:
        raise ValueError("at least one hardware metric or an interface OID definition is required")
    cpu_cfg, mem_cfg = defs.get("cpu", {}), defs.get("memory", {})
    src = _clean_text(source, 32).casefold() or "custom"
    src = src if src in {"official", "custom", "legacy"} else "custom"
    tpl_name = _clean_text(payload.get("template_name") if payload.get("template_name") is not None else " / ".join(p for p in (vendor, model) if p), 160)
    scope = _profile_scope_from_payload(payload)
    now, pid = _utc_now(), f"snmp-profile-{uuid.uuid4().hex[:12]}"
    pcols = _table_columns(conn, "snmp_metric_profiles")
    fields = ["id", "vendor_key", "vendor_name", "model_key", "model_name", "cpu_oid", "memory_oid", "cpu_config_json", "memory_config_json", "metric_definitions_json", "interface_config_json", "created_at", "updated_at", "updated_by"]
    values: list[Any] = [pid, vkey, vendor, mkey, model, str(cpu_cfg.get("oid") or ""), str(mem_cfg.get("oid") or ""), _config_json(cpu_cfg), _config_json(mem_cfg), _config_json(defs), _config_json(if_cfg), now, now, updated_by]
    if {"template_name", "source", "official_preset_id"}.issubset(pcols):
        fields.extend(("template_name", "source", "official_preset_id"))
        values.extend((tpl_name, src, _clean_text(official_preset_id, 160)))
    for f, v in _scope_column_values(scope).items():
        if f in pcols:
            fields.append(f)
            values.append(v)
    conn.execute(f"INSERT INTO snmp_metric_profiles ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})", tuple(values))
    invalidate_metric_profile_cache()
    return dict(_fetch_profile_row(conn, pid))

def apply_official_model_preset(conn, preset_id: str, updated_by: str = "") -> dict[str, Any]:
    norm_pid = str(preset_id or "").strip()
    if not norm_pid:
        raise ValueError("preset_id is required")
    from services.snmp_preset_service import list_preset_profiles
    preset = next((i for i in list_preset_profiles() if str(i.get("id") or "") == norm_pid), None)
    if not preset:
        raise ValueError("Official SNMP preset not found")
    if preset.get("testable") is False or not preset.get("metric_definitions"):
        raise ValueError("This official SNMP preset must be verified before it can be applied")
    payload = {
        "vendor": preset.get("vendor"), "model": preset.get("model"),
        "metric_definitions": preset.get("metric_definitions") or {}, "interface_config": preset.get("interface_config") or {},
        "platforms": preset.get("platforms") or preset.get("supported_platforms") or [],
        "software_version_scope": [preset.get("firmware_scope")] if preset.get("firmware_scope") else [],
    }
    vendor, model, vkey, mkey = _profile_identity(conn, payload)
    pcols = _table_columns(conn, "snmp_metric_profiles")
    sel = _profile_select_cols(conn)
    has_off = {"official_preset_id", "source"}.issubset(pcols)
    existing = (
        conn.execute(f"SELECT {sel} FROM snmp_metric_profiles WHERE official_preset_id = ? AND LOWER(COALESCE(source, '')) = 'official' ORDER BY updated_at DESC, id LIMIT 1", (norm_pid,)).fetchone()
        if has_off else
        conn.execute(f"SELECT {sel} FROM snmp_metric_profiles WHERE vendor_key = ? AND model_key = ?", (vkey, mkey)).fetchone()
    )
    if existing:
        payload["template_name"] = _row_value(existing, "template_name", "") or " / ".join(p for p in (vendor, model) if p)
        prof, mode = update_model_metric_profile(conn, str(_row_value(existing, "id", "")), payload, updated_by, allow_official=True), "updated"
    else:
        prof, mode = create_model_metric_profile(conn, payload, updated_by, source="official", official_preset_id=norm_pid), "created"
    prof.update({"applied_preset_id": norm_pid, "applied_preset_family_id": str(preset.get("family_id") or ""), "applied_mode": mode, "source": "official" if has_off else "official_preset"})
    return prof

def update_model_metric_profile(conn, profile_id: str, payload: Mapping[str, Any], updated_by: str = "", *, allow_official: bool = False) -> dict[str, Any]:
    row = _fetch_profile_row(conn, profile_id)
    if not row:
        raise ValueError("Model metric profile not found")
    cur_src = str(_row_value(row, "source", "custom") or "custom").casefold()
    if cur_src == "official" and not allow_official:
        raise ValueError("Official templates are read-only; clone the template before editing")
    vendor, model, vkey, mkey = _profile_identity(conn, payload, row)
    if_cfg = _validated_interface_values(payload)
    defs = _validated_profile_values(payload, allow_empty=bool(if_cfg))
    if not defs and not if_cfg:
        raise ValueError("at least one hardware metric or an interface OID definition is required")
    cpu_cfg, mem_cfg = defs.get("cpu", {}), defs.get("memory", {})
    tpl_name = _clean_text(payload.get("template_name") if payload.get("template_name") is not None else (_row_value(row, "template_name", "") or " / ".join(p for p in (vendor, model) if p)), 160)
    scope = _profile_scope_from_payload(payload, row)
    pcols = _table_columns(conn, "snmp_metric_profiles")
    assigns = [
        "vendor_key = ?", "vendor_name = ?", "model_key = ?", "model_name = ?", "cpu_oid = ?", "memory_oid = ?",
        "cpu_config_json = ?", "memory_config_json = ?", "metric_definitions_json = ?", "interface_config_json = ?",
        "verification_status = 'unverified'", "last_test_at = NULL", "last_test_device_id = ''",
        "last_test_message = 'Metric definition changed; live verification required'",
        "interface_verification_status = 'unverified'", "interface_last_test_at = NULL",
        "interface_last_test_device_id = ''", "interface_last_test_message = 'Interface definition changed; live verification required'",
    ]
    values: list[Any] = [vkey, vendor, mkey, model, str(cpu_cfg.get("oid") or ""), str(mem_cfg.get("oid") or ""), _config_json(cpu_cfg), _config_json(mem_cfg), _config_json(defs), _config_json(if_cfg)]
    if {"template_name", "source", "official_preset_id"}.issubset(pcols):
        assigns.extend(("template_name = ?", "source = ?", "official_preset_id = ?"))
        values.extend((tpl_name, cur_src, str(_row_value(row, "official_preset_id", "") or "")))
    for f, v in _scope_column_values(scope).items():
        if f in pcols:
            assigns.append(f"{f} = ?")
            values.append(v)
    assigns.extend(("updated_at = ?", "updated_by = ?"))
    values.extend((_utc_now(), updated_by, profile_id))
    conn.execute(f"UPDATE snmp_metric_profiles SET {', '.join(assigns)} WHERE id = ?", tuple(values))
    invalidate_metric_profile_cache()
    return dict(_fetch_profile_row(conn, profile_id))

def mark_model_metric_profile_test(conn, profile_id: str, device_id: str, passed: bool | None = None, message: str = '', *, hardware_passed: bool | None = None, interface_passed: bool | None = None, interface_message: str = '') -> dict[str, Any]:
    if not conn.execute("SELECT id FROM snmp_metric_profiles WHERE id = ?", (profile_id,)).fetchone():
        raise ValueError("Model metric profile not found")
    if hardware_passed is None and passed is not None:
        hardware_passed = bool(passed)
    now, assigns, values = _utc_now(), [], []
    if hardware_passed is not None:
        assigns.extend(('verification_status = ?', 'last_test_at = ?', 'last_test_device_id = ?', 'last_test_message = ?'))
        values.extend(('verified' if hardware_passed else 'failed', now, device_id, _clean_text(message, 500)))
    if interface_passed is not None:
        assigns.extend(('interface_verification_status = ?', 'interface_last_test_at = ?', 'interface_last_test_device_id = ?', 'interface_last_test_message = ?'))
        values.extend(('verified' if interface_passed else 'failed', now, device_id, _clean_text(interface_message, 500)))
    if assigns:
        conn.execute(f"UPDATE snmp_metric_profiles SET {', '.join(assigns)} WHERE id = ?", (*values, profile_id))
    invalidate_metric_profile_cache()
    return dict(_fetch_profile_row(conn, profile_id))

def delete_model_metric_profile(conn, profile_id: str) -> bool:
    if not conn.execute("SELECT id FROM snmp_metric_profiles WHERE id = ?", (profile_id,)).fetchone():
        raise ValueError("Model metric profile not found")
    if "snmp_metric_profile_id" in _table_columns(conn, "devices"):
        binding = conn.execute("SELECT COUNT(*) AS count FROM devices WHERE snmp_metric_profile_id = ?", (profile_id,)).fetchone()
        if int(_row_value(binding, "count", 0) or 0) > 0:
            raise ValueError("Template is still bound to devices; unbind it before deleting")
    conn.execute("DELETE FROM snmp_metric_profiles WHERE id = ?", (profile_id,))
    invalidate_metric_profile_cache()
    return True
__all__ = [
    "SUPPORTED_AGGREGATIONS", "SUPPORTED_COUNTER_UNITS", "SUPPORTED_METRIC_KEYS", "SUPPORTED_METRIC_MODES",
    "HEALTH_METRIC_KEYS", "ALERT_METRIC_COLLECTION_BINDINGS", "annotate_devices_with_snmp_profile",
    "apply_official_model_preset", "bind_model_metric_profile", "create_model_metric_profile",
    "delete_model_metric_profile", "get_model_metric_profile_mapping", "get_alert_metric_collection",
    "invalidate_metric_profile_cache", "list_model_metric_profiles", "list_model_metric_profiles_page",
    "list_model_metric_profile_devices", "list_alert_metric_collections", "mark_model_metric_profile_test",
    "metric_config_hash", "normalize_metric_config", "normalize_interface_config", "normalize_model_key",
    "normalize_platform_key", "normalize_vendor_key", "normalize_vendor_name", "unbind_model_metric_profile",
    "profile_metric_config", "profile_metric_definitions", "validate_metric_definitions", "profile_interface_config",
    "resolve_metric_oids", "resolve_metric_profile_candidate", "profile_scope_match",
    "resolve_health_metric_profiles", "resolve_metric_profiles", "update_model_metric_profile",
]
