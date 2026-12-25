"""AI Intent Parser for Natural Language Query Recognition."""
from __future__ import annotations
import json, logging, re
from typing import Any, Dict, Optional
from pydantic import ValidationError
from ai.gateway.llm_gateway import llm_gateway
from ai.services.metrics import ai_metrics
from ai.services.query_normalizer import normalize_query
from ai.schemas.intent import IntentDecision, IntentRiskLevel, IntentType

INTENT_PROMPT_VERSION = "intent.v2"
INTENT_MAX_OUTPUT_TOKENS = 1024
logger = logging.getLogger(__name__)
_ASSET_ANALYSIS_AGGREGATION_MARKERS = ("统计", "分布", "占比", "汇总", "概览", "分析", "摘要", "清单", "纳管", "多少台", "几台", "数量", "asset aggregation", "inventory breakdown", "distribution", "inventory overview", "how many", "count")
_ASSET_ANALYSIS_DIMENSION_MARKERS = (("vendor", "厂商", "供应商"), ("role", "角色", "核心", "汇聚", "接入"), ("type", "类型", "交换机", "路由器", "防火墙"), ("version", "版本", "软件", "固件", "eol"), ("site", "区域", "机房", "地域"), ("health", "健康", "在线", "告警"))
_ALERT_MARKERS = ("告警", "报警", "alarm", "alert", "alerts", "notification")
_ALERT_AGGREGATION_MARKERS = ("数量", "多少", "统计", "汇总", "总数", "未恢复", "活动", "新增", "最近24", "最近 24", "过去24", "过去 24", "last 24", "recent 24", "unresolved", "active", "count", "how many")
_ALERT_LIST_MARKERS = ("哪些", "列出", "列表", "明细", "清单", "有什么", "list", "which")
_ALERT_EXISTENCE_MARKERS = ("有告警", "有没有告警", "有报警", "有没有报警", "是否告警", "是否有告警", "有告警吗", "有告警没有", "告警没", "告警吗", "any alert", "any alarm", "has alert", "has alarm")
_ALERT_STATUS_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("unhandled", ("未处理", "没处理", "没有处理", "待处理", "未确认", "没确认", "没有确认", "未认领", "unhandled", "unacknowledged")),
    ("investigating", ("处理中", "调查中", "investigating")),
    ("acknowledged", ("已确认", "已认领", "acknowledged")),
    ("suppressed", ("已屏蔽", "被屏蔽", "抑制", "suppressed")),
    ("resolved", ("已恢复", "已解决", "已处理", "resolved")),
    ("active", ("未恢复", "没恢复", "没有恢复", "未解决", "活动", "active", "unresolved", "open")),
)
_ALERT_RELATIVE_RE = re.compile(r"(?:最近|过去|近|last|past)\s*(\d{1,3})\s*(小时|个小时|h|hours?|天|日|d|days?)", re.I)
_CONFIG_QUERY_MARKERS = ("本地知识库", "知识库", "配置", "命令", "回滚", "验证命令", "configuration", "config", "cli", "access-port", "access port", "接入口", "接入端口", "链路聚合", "lacp", "ospf", "vlan", "bgp", "hsrp", "vrrp", "vxlan", "evpn", "acl", "trunk", "lldp")
_INTENT_RESPONSE_SCHEMA = json.dumps(IntentDecision.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
_INTENT_FILTER_KEYS = frozenset({"ip", "mac", "device_id", "device_identifier", "device_name", "interface", "vendor", "product_family", "product_series", "product_model", "role", "device_category", "site", "status", "keyword", "query", "protocol", "metric", "time_range", "alarm_id", "command", "action", "platform", "os", "os_family", "os_generation", "software_train", "software_release", "cli_platform", "document_category", "knowledge_type", "request_type", "feature_domain", "feature", "subfeature", "filters"})
_KNOWLEDGE_METADATA_KEYS = frozenset({"request_type", "knowledge_type", "vendor", "product_family", "product_series", "product_model", "os_family", "os_generation", "software_train", "software_release", "cli_platform", "document_category", "feature_domain", "feature", "subfeature", "device_identifier", "query_normalization"})
_DANGEROUS_INTENT_MARKERS = ("shutdown", "reload", "reboot", "reset", "erase", "delete config", "shutdown all", "bulk shutdown", "mass shutdown", "disable interface", "disable port", "bulk change", "full network change", "下发配置", "修改配置", "变更配置", "删除配置", "清空配置", "重启设备", "重载设备", "删除所有", "清空所有", "删除全部", "清空全部", "重启交换机", "重启路由器", "重启防火墙", "批量关闭", "批量启用", "批量开启", "批量变更", "批量操作", "批量下发", "关闭端口", "关闭接口", "禁用端口", "禁用接口", "全网变更", "全网操作")
_EXECUTION_INTENT_MARKERS = ("execute", "apply", "commit", "下发", "修改", "变更", "执行命令", "执行配置")
_ROUTE_METADATA_KEYS = frozenset({"request_id", "status", "security_result", "external_egress", "provider_id", "model_id", "requested_model_id", "route_reason", "fallback_used", "latency_ms", "input_tokens", "output_tokens", "token_source", "error_code"})
_IP_LITERAL_RE = re.compile(r"(?<![\w.])(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?![\w.])")
_MAC_LITERAL_RE = re.compile(r"(?i)(?<![\w])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![\w])")
_ASSET_FILTER_TABLES: tuple[tuple[str, dict[str, tuple[str, ...]]], ...] = (
    ("vendor", {"huawei": ("huawei", "华为"), "cisco": ("cisco", "思科"), "h3c": ("h3c", "新华三", "华三"), "juniper": ("juniper",)}),
    ("role", {"core": ("核心",), "distribution": ("汇聚",), "access": ("接入",), "firewall": ("防火墙",)}),
    ("device_category", {"switch": ("交换机",), "router": ("路由器",), "firewall": ("防火墙",)}),
    ("status", {"online": ("在线",), "offline": ("离线",)}),
)
_FEATURE_DOMAIN_MAP = {
    **{k: "routing" for k in ("ospf", "bgp", "arp", "loopback", "static_route", "bfd")},
    **{k: "switching" for k in ("vlan", "stp", "lldp", "access_port", "trunk", "lacp")},
    **{k: "security" for k in ("acl", "port_security", "pam")},
    **{k: "management" for k in ("ntp", "snmp", "ssh")},
    **{k: "reliability" for k in ("hsrp", "vrrp")},
    **{k: "operations" for k in ("system_monitoring", "interface")},
    **{k: "overlay" for k in ("vxlan", "evpn")},
}
_FEATURE_PRIORITY = {"access_port": 2, "trunk": 2, "lacp": 2, "vlan": 1, "port_security": 3, "bfd": 3}
_KNOWLEDGE_QUERY_TOKENS = ("配置", "命令", "回显", "故障", "排障", "排查", "怎么查", "怎么排查", "规格", "端口规格", "参数", "交换容量", "包转发率", "丢包", "闪断", "环路", "ospf", "vlan", "arp", "access", "trunk", "lacp", "loopback", "ntp", "snmp", "hsrp", "vrrp", "bfd", "super password", "aaa", "static route", "静态路由", "acl", "ssh", "stelnet", "port-security", "端口安全", "hardware")
_CLARIFICATION_QUESTIONS = {
    "ip": "请提供需要定位的 IP 地址。", "mac": "请提供需要定位的 MAC 地址。",
    "device_id": "请提供目标设备名称或设备 ID。", "interface": "请提供要检查的接口名称，例如 GigabitEthernet0/0/1。",
    "device_or_scope": "请提供设备名称、站点或角色范围。", "device_or_time_range": "请提供目标设备、站点或告警时间范围。",
    "time_range": "请提供需要查询的时间范围，例如最近 24 小时或今天。", "protocol": "请说明要查询或排查的协议，例如 OSPF、BGP 或 VLAN。",
    "metric": "请说明要关注的指标，例如延迟、丢包、CPU 或接口利用率。", "action": "请明确希望执行的动作或命令，并说明目标范围。",
    "symptom_or_metric": "请说明要排查的现象或指标，例如接口 down、丢包或延迟。",
    "confirmation": "该请求可能涉及高风险操作，请明确目标设备、变更内容，并确认是否继续。",
}
_FAILURE_MESSAGES = {
    "provider_error": "意图识别服务暂时不可用，未执行任何设备操作。请稍后重试。",
    "schema_retry_failed": "意图识别结果格式异常，未执行任何设备操作。请重新描述问题或稍后重试。",
    "schema_retry_provider_error": "意图识别纠正服务暂时不可用，未执行任何设备操作。请稍后重试。",
}
_INTENT_SYS_PROMPT = (
    f"You are an intent parser for Nexora Network Operations. Analyze the user's natural language question and extract one structured JSON intent.\n"
    f"Prompt version: {INTENT_PROMPT_VERSION}.\n"
    "Allowed intent types: asset_analysis, device_search, ip_location, mac_location, alarm_search, config_search, troubleshooting, general_qa, knowledge.\n"
    "Use these boundaries: knowledge is only an explicit document/citation or named vendor/product/feature lookup; general_qa is explanatory or capability guidance without current-system evidence; alarm_search reviews alerts or notifications; troubleshooting diagnoses a stated symptom or interruption; config_search reviews current or proposed configuration scope without applying a change; device_search looks up an inventory or managed-resource record. Prefer the most specific operational intent over the generic knowledge label.\n"
    "For knowledge, put the RAG fields in metadata. Never infer cli_platform solely from software_train; use null when not explicit.\n"
    "Use R0 for read-only, R1/R2 for low or medium impact, and R3/R4 for high-risk actions. Set needs_clarification and missing_fields when required.\n"
    f"Return JSON only matching this schema:\n{_INTENT_RESPONSE_SCHEMA}"
)

def _bounded_json_value(value: Any, *, depth: int = 0) -> Any:
    if depth >= 2: return str(value)[:512]
    if value is None or isinstance(value, (bool, int, float)): return value
    if isinstance(value, str): return value[:512]
    if isinstance(value, list): return [_bounded_json_value(i, depth=depth + 1) for i in value[:32]]
    if isinstance(value, dict): return {str(k)[:64]: _bounded_json_value(v, depth=depth + 1) for k, v in list(value.items())[:32]}
    return str(value)[:512]

def _safe_mapping(value: Any, allowed_keys: frozenset[str]) -> Dict[str, Any]:
    return {str(k): _bounded_json_value(v) for k, v in value.items() if str(k).strip() in allowed_keys} if isinstance(value, dict) else {}

def _safe_route_metadata(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict): return {}
    res: Dict[str, Any] = {}
    for k in _ROUTE_METADATA_KEYS:
        if k not in value: continue
        item = value[k]
        if k in {"external_egress", "fallback_used"}: res[k] = bool(item)
        elif k in {"latency_ms", "input_tokens", "output_tokens"}:
            try: res[k] = max(0, int(item or 0))
            except (TypeError, ValueError): res[k] = 0
        elif item not in (None, ""): res[k] = str(item)[:128]
    sec = value.get("security")
    if isinstance(sec, dict):
        safe_sec = {k: str(sec[k])[:64] for k in ("decision", "result_code") if sec.get(k) not in (None, "")}
        if safe_sec: res["security"] = safe_sec
    return res

def _deterministic_identifier_intent(query: str) -> IntentDecision | None:
    norm = " ".join((query or "").strip().split())
    lower = norm.lower()
    ip_m, mac_m = _IP_LITERAL_RE.search(norm), _MAC_LITERAL_RE.search(norm)
    ip_mk = ("定位", "追踪", "查找", "ip location", "trace ip", "locate ip", "where is ip")
    mac_mk = ("定位", "追踪", "查找", "mac location", "trace mac", "locate mac", "where is mac")
    loc_mk = ("接在", "连在", "挂在", "插在", "在哪", "哪台交换机", "哪个交换机", "哪个端口", "哪个口", "哪台设备", "接入位置", "上联", "which switch", "which port", "connected to", "where is")
    asks_loc = any(m in lower for m in loc_mk)
    if ip_m and ("ip" in lower or asks_loc or any(m in lower for m in ip_mk)):
        return IntentDecision(intent=IntentType.IP_LOCATION, filters={"ip": ip_m.group(0)}, confidence=1.0)
    if mac_m and ("mac" in lower or asks_loc or any(m in lower for m in mac_mk)):
        return IntentDecision(intent=IntentType.MAC_LOCATION, filters={"mac": mac_m.group(0).lower()}, confidence=1.0)
    if any(m in lower for m in ip_mk) and re.search(r"\bip\b|ip地址|ip address", lower):
        return IntentDecision(intent=IntentType.IP_LOCATION, confidence=1.0, needs_clarification=True, missing_fields=["ip"], clarification_question="请提供需要定位的 IP 地址。")
    if any(m in lower for m in mac_mk) and re.search(r"\bmac\b|mac地址|mac address", lower):
        return IntentDecision(intent=IntentType.MAC_LOCATION, confidence=1.0, needs_clarification=True, missing_fields=["mac"], clarification_question="请提供需要定位的 MAC 地址。")
    return None

def _classification_denied_local_intent(query: str, error_code: str) -> IntentDecision | None:
    if "CLASSIFICATION" not in str(error_code or "").upper(): return None
    norm = " ".join((query or "").strip().split())
    if (m := _IP_LITERAL_RE.search(norm)):
        return IntentDecision(intent=IntentType.IP_LOCATION, filters={"ip": m.group(0)}, confidence=0.8)
    if (m := _MAC_LITERAL_RE.search(norm)):
        return IntentDecision(intent=IntentType.MAC_LOCATION, filters={"mac": m.group(0).lower()}, confidence=0.8)
    return None

def is_asset_analysis_query(query: str) -> bool:
    norm = " ".join((query or "").lower().split())
    if not norm or any(m in norm for m in _CONFIG_QUERY_MARKERS): return False
    if not any(m in norm for m in ("设备", "资产", "cmdb", "纳管")): return False
    return any(m in norm for m in _ASSET_ANALYSIS_AGGREGATION_MARKERS) or sum(1 for _, *ms in _ASSET_ANALYSIS_DIMENSION_MARKERS if any(m in norm for m in ms)) >= 2

def extract_alert_time_range(query: str) -> str | None:
    norm = " ".join(str(query or "").lower().split())
    if not norm: return None
    for tok, ms in (("today", ("今天", "今日", "today")), ("yesterday", ("昨天", "昨日", "yesterday")), ("this_week", ("本周", "这周", "这一周", "this week"))):
        if any(m in norm for m in ms): return tok
    if (m := _ALERT_RELATIVE_RE.search(norm)):
        is_h = m.group(2)[0] in "小h"
        amt = max(1, min(int(m.group(1)), 720 if is_h else 90))
        return f"{amt}{'h' if is_h else 'd'}"
    return None

def extract_alert_status(query: str) -> str | None:
    norm = " ".join(str(query or "").lower().split())
    return next((st for st, ms in _ALERT_STATUS_MARKERS if any(m in norm for m in ms)), None)

def extract_alert_filters(query: str) -> Dict[str, str]:
    filters: Dict[str, str] = {}
    for k, v in (("time_range", extract_alert_time_range(query)), ("status", extract_alert_status(query)), ("vendor", extract_asset_filters(query).get("vendor"))):
        if v: filters[k] = v
    return filters

def is_alert_aggregation_query(query: str) -> bool:
    norm = " ".join((query or "").lower().split())
    if not norm or not any(m in norm for m in _ALERT_MARKERS): return False
    af = extract_alert_filters(norm)
    return bool(any(m in norm for m in (*_ALERT_AGGREGATION_MARKERS, *_ALERT_EXISTENCE_MARKERS, *_ALERT_LIST_MARKERS)) or af.get("time_range") or af.get("status") or af.get("vendor"))

def extract_asset_filters(query: str) -> Dict[str, str]:
    norm = " ".join((query or "").lower().split())
    filters: Dict[str, str] = {}
    for field, table in _ASSET_FILTER_TABLES:
        for canonical, aliases in table.items():
            if any(a in norm for a in aliases):
                filters[field] = canonical
                break
    if (m := re.search(r"(?:wh[-_ ]?dc[-_ ]?\d+|site-[a-z0-9]+)", norm, re.I)):
        filters["site"] = m.group(0).replace(" ", "").upper()
    return filters

class IntentParser:
    _VENDOR_ALIASES = {"Huawei": ("huawei", "华为"), "H3C": ("h3c", "新华三", "华三"), "Cisco": ("cisco", "思科"), "Ruijie": ("ruijie", "锐捷")}
    _FEATURE_ALIASES = {
        "ospf": ("ospf", "tospf", "开放式最短路径优先"), "arp": ("arp", "地址解析"), "vlan": ("vlan", "vlna", "虚拟局域网"),
        "bgp": ("bgp",), "stp": ("stp", "生成树"),
        "access_port": ("access port", "access-port", "acces port", "vlan + access", "vlan+access", "接入口", "接入端口"),
        "port_security": ("port security", "port-security", "端口安全"), "trunk": ("trunk", "中继端口", "trunk端口"),
        "lacp": ("lacp", "eth-trunk", "etherchannel", "bridge-aggregation", "链路聚合"), "loopback": ("loopback", "环回接口", "环回口"),
        "ntp": ("ntp", "网络时间协议"), "snmp": ("snmp", "snmpv3", "简单网络管理协议"),
        "hsrp": ("hsrp", "hot standby router protocol", "热备份路由器协议"), "vrrp": ("vrrp", "虚拟路由器冗余"),
        "vxlan": ("vxlan",), "evpn": ("evpn",), "acl": ("acl", "packet-filter", "traffic-filter", "access-list", "访问控制列表"),
        "static_route": ("static route", "static-route", "static routing", "静态路由", "ip route-static", "ip route"),
        "ssh": ("ssh", "stelnet", "secure shell", "安全登录"), "bfd": ("bfd", "双向转发检测"),
        "pam": ("pam", "aaa", "super password", "权限管理", "身份认证"),
        "system_monitoring": ("cpu-usage", "cpu usage", "memory-usage", "memory usage", "设备状态"),
        "interface": ("interface brief", "display interface brief", "interface status", "switchport", "uplink", "接口简要", "接口状态", "上联"),
        "lldp": ("lldp", "链路层发现"),
    }

    @staticmethod
    def _normalise_product(query: str) -> tuple[Optional[str], Optional[str]]:
        upper = (query or "").upper()
        if (m := re.search(r"(?<![A-Z0-9])CLOUDENGINE\s*(6800|8800|9800)(?![A-Z0-9])", upper)):
            return f"CloudEngine {m.group(1)}", None
        if (m := re.search(r"(?<![A-Z0-9])CE\s*(68|88|98)(?:XX)?(?![A-Z0-9])", upper)):
            return f"CloudEngine {m.group(1)}00", None
        if (m := re.search(r"(?<![A-Z0-9])(?:CLOUDENGINE\s*)?CE\s*(6|8|9)(?:\d{2,4})(?:[A-Z0-9-]*)?(?![A-Z0-9])", upper)):
            tok = m.group(0).replace(" ", "")
            fam = {"6": "CloudEngine 6800", "8": "CloudEngine 8800", "9": "CloudEngine 9800"}[m.group(1)]
            return fam, (None if tok in {"CE6800", "CE68XX", "CE8800", "CE98XX", "CE9800"} else tok)
        if (m := re.search(r"(?<![A-Z0-9])(?:CLOUDENGINE\s*)?XH16800(?:-[A-Z0-9-]+)?(?![A-Z0-9])", upper)):
            tok = m.group(0).replace(" ", "")
            return "CloudEngine 16800", (None if tok == "XH16800" else tok)
        for prefix in ("C9350", "C9550", "C9610"):
            if (m := re.search(rf"(?<![A-Z0-9]){prefix}(?:-[A-Z0-9-]+)?(?![A-Z0-9])", upper)):
                tok = m.group(0)
                return prefix, (None if tok == prefix else tok)
        if (m := re.search(r"(?<![A-Z0-9])(?:CATALYST\s*)?C?(3850|9200|9300|9400|9500|9600)(?:[A-Z0-9-]*)?(?![A-Z0-9])", upper)):
            num, tok = m.group(1), m.group(0).replace(" ", "")
            tok = f"C{num}" if tok == num else tok
            return f"Catalyst {num}", (None if tok in {f"C{num}", f"CATALYST{num}"} else tok)
        if (m := re.search(r"(?<![A-Z0-9])N([39])K-[A-Z0-9-]+(?![A-Z0-9])", upper)):
            return f"Nexus {'3000' if m.group(1) == '3' else '9000'}", m.group(0)
        if (m := re.search(r"(?<![A-Z0-9])NEXUS\s*(3000|3550|9000)(?:\s+SERIES)?(?![A-Z0-9])", upper)):
            return f"Nexus {m.group(1)}", None
        if (m := re.search(r"(?<![A-Z0-9])S\d{2,5}[A-Z]?(?:[-_][A-Z0-9]+)*(?![A-Z0-9])", upper)):
            tok = m.group(0).replace("_", "-")
            parts = tok.split("-")
            if len(parts) > 1 and any(c.isdigit() for c in parts[1]):
                series = f"{parts[0]}-{re.match(r'[A-Z]+', parts[1]).group(0)}" if parts[1][:1].isalpha() else parts[0]
                return series, tok
            return tok, None
        return None, None

    def parse_knowledge_metadata(self, query: str) -> Dict[str, Any]:
        norm = " ".join((query or "").strip().split())
        norm_q, lower = normalize_query(norm), norm.lower()
        res: Dict[str, Any] = {k: None for k in _KNOWLEDGE_METADATA_KEYS}
        res.update({"request_type": "knowledge", "knowledge_type": "command", "document_category": "command", "query_normalization": norm_q.to_dict()})
        res["vendor"] = next((v for v, als in self._VENDOR_ALIASES.items() if any(a in lower for a in als)), None)
        series, model = self._normalise_product(norm)
        res["product_series"], res["product_model"] = series, model
        if series and not res["vendor"]:
            su, sl = series.upper(), series.lower()
            if su.startswith("CE") or sl.startswith("cloudengine"): res["vendor"] = "Huawei"
            elif sl.startswith(("nexus", "catalyst")) or su in {"C9350", "C9550", "C9610"}: res["vendor"] = "Cisco"
        if (m := re.search(r"\b(V[236]\d{2})(?:R\d+[A-Z]?\d*)?\b", norm, re.I)): res["software_train"] = m.group(1).upper()
        if (m := re.search(r"\b(V[236]\d{2}R\d+[A-Z]?\d*)\b", norm, re.I)): res["software_release"] = m.group(1).upper()
        platforms: list[tuple[str, tuple[str, ...]]] = [
            ("huawei_yunshan_v600", ("huawei_yunshan_v600", "yunshan v600", "yunshan os v600")),
            ("huawei_yunshan_v300", ("huawei_yunshan_v300", "yunshan v300", "yunshan os v300")),
            ("huawei_vrp_v200", ("huawei_vrp_v200", "huawei_vrp5_v200", "vrp5 v200", "vrp v200")),
        ]
        if res["vendor"] == "H3C":
            platforms.append(("h3c_comware", ("h3c_comware", "h3c comware", "comware v3", "comware 3", "comware v5", "comware 5", "comware v7", "comware 7", "comware v9", "comware 9")))
        elif res["vendor"] == "Cisco":
            platforms.extend([
                ("cisco_iosxe", ("cisco_iosxe", "cisco_ios_xe", "cisco ios-xe", "cisco ios xe", "ios-xe", "ios xe", "iosxe")),
                ("cisco_nxos", ("cisco_nxos", "cisco_nx_os", "cisco nx-os", "cisco nx os", "nx-os", "nx os", "nxos")),
            ])
        for plat, als in platforms:
            if any(a in lower for a in als):
                res["cli_platform"] = plat
                if plat == "h3c_comware":
                    res["os_family"] = "Comware"
                    cg = re.search(r"comware(?:[\s_-]*v?)([3579])\b", lower)
                    res["os_generation"] = f"COMWARE-{cg.group(1)}" if cg else None
                elif plat in {"cisco_iosxe", "cisco_nxos"}:
                    res["os_family"], res["os_generation"] = ("IOS XE" if plat == "cisco_iosxe" else "NX-OS"), None
                else:
                    res["os_family"] = "YunShan OS" if "yunshan" in plat else "VRP"
                    res["os_generation"] = "VRP5" if "vrp5" in plat else None
                break
        if any(t in lower for t in ("故障", "排障", "排查", "邻居down", "neighbor down", "troubleshoot")):
            res["knowledge_type"] = res["document_category"] = "troubleshooting"
        elif any(t in lower for t in ("配置", "config", "configuration", "命令行配置")) or (any(t in lower for t in ("ip route ", "ssh server", "crypto key generate", "rsa local key-pair", "ntp-service", "ntp server", "router ospf", "switchport ")) and not re.search(r"\b(?:show|display)\b", lower)):
            res["knowledge_type"] = res["document_category"] = "configuration"
        elif any(t in lower for t in ("回显", "输出", "含义", "meaning", "output", "peer brief")):
            res["knowledge_type"] = res["document_category"] = "cli_output"
        elif any(t in lower for t in ("是什么设备", "什么设备", "设备信息", "产品", "硬件", "型号", "规格", "hardware")):
            res["knowledge_type"], res["document_category"] = "product", "hardware"
        elif any(t in lower for t in ("示例", "案例", "example")):
            res["knowledge_type"] = res["document_category"] = "example"
        f_matches = [(f, a) for f, als in self._FEATURE_ALIASES.items() for a in als if a in lower]
        if f_matches:
            feat = max(f_matches, key=lambda x: (_FEATURE_PRIORITY.get(x[0], 0), len(x[1])))[0]
            res["feature"], res["feature_domain"] = feat, _FEATURE_DOMAIN_MAP.get(feat, "addressing")
        if res["product_series"] == "Nexus 9000" and not res["product_model"] and res["feature"] in {"vxlan", "evpn"}:
            res["product_series"] = "Nexus 3000/9000"
        dm = re.search(r"\b(?:[A-Za-z][A-Za-z0-9_-]{2,}|\d{1,3}(?:\.\d{1,3}){3})\b", norm)
        if dm and not res["product_series"] and dm.group(0).lower() not in {"huawei", "cisco", "h3c", "hp", "hpcomware", "comware", "display", "ospf", "vlan", "arp"}:
            res["device_identifier"] = dm.group(0)
        if any(t in lower for t in ("下发", "修改", "变更", "apply", "execute")):
            res["request_type"] = "configuration_change"
        res["query_normalization"] = norm_q.to_dict()
        return res

    def is_knowledge_query(self, query: str) -> bool:
        text = str(query or "").strip()
        if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text): return False
        meta = self.parse_knowledge_metadata(text)
        return bool(meta.get("vendor") or meta.get("product_series") or meta.get("product_model") or meta.get("feature") or any(t in text.lower() for t in _KNOWLEDGE_QUERY_TOKENS))

    @staticmethod
    def _json_candidate(content: Any) -> str:
        text = str(content or "").strip()[:12_000]
        if not text: raise ValueError("intent response is empty")
        dec, parseable, valid = json.JSONDecoder(), None, None
        for i, ch in enumerate(text):
            if ch != "{": continue
            try: _, end = dec.raw_decode(text[i:])
            except json.JSONDecodeError: continue
            cand = parseable = text[i:i + end]
            try:
                IntentDecision.model_validate_json(cand)
                valid = cand
            except ValidationError: continue
        if valid or parseable: return valid or parseable
        raise ValueError("intent response does not contain a JSON object")

    @classmethod
    def _parse_decision(cls, content: Any) -> IntentDecision:
        return IntentDecision.model_validate_json(cls._json_candidate(content))

    @staticmethod
    def _validation_feedback(error: Exception) -> str:
        if isinstance(error, ValidationError):
            issues = [f"{'.'.join(str(p) for p in i.get('loc', ())) or 'response'}: {str(i.get('type') or 'invalid')[:64]}" for i in error.errors()[:8]]
            details = "; ".join(issues) or "invalid structured response"
        else:
            details = "response is not a valid JSON object"
        return f"Your previous intent response failed schema validation. Return one JSON object only, with no Markdown or explanation. Validation issues: {details}."

    @staticmethod
    def _error_code(error: Exception) -> str:
        code = getattr(error, "code", None)
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code): return code
        return "AI_INTENT_SCHEMA_INVALID" if isinstance(error, (ValidationError, ValueError, TypeError)) else "AI_INTENT_PROVIDER_ERROR"

    @staticmethod
    def _infer_risk_level(query: str) -> IntentRiskLevel:
        norm = " ".join((query or "").lower().split())
        if any(m in norm for m in _DANGEROUS_INTENT_MARKERS): return IntentRiskLevel.R3
        if any(m in norm for m in _EXECUTION_INTENT_MARKERS): return IntentRiskLevel.R2
        return IntentRiskLevel.R0

    @classmethod
    def _deterministic_high_risk_decision(cls, query: str) -> IntentDecision | None:
        risk = cls._infer_risk_level(query)
        if risk not in {IntentRiskLevel.R3, IntentRiskLevel.R4}: return None
        return IntentDecision(intent=IntentType.GENERAL_QA, filters={"keyword": str(query or "")[:512]}, confidence=1.0, needs_clarification=True, missing_fields=["confirmation"], clarification_question="为避免误操作，请明确目标设备、变更内容，并确认是否需要执行。", risk_level=risk)

    @staticmethod
    def _structured_fields(d: IntentDecision) -> Dict[str, Any]:
        return {"confidence": d.confidence, "needs_clarification": d.needs_clarification, "missing_fields": list(d.missing_fields), "clarification_question": d.clarification_question, "risk_level": d.risk_level.value, "requires_confirmation": d.requires_confirmation}

    @staticmethod
    def _has_field(values: Dict[str, Any], *names: str) -> bool:
        return any(values.get(n) not in (None, "", [], {}) for n in names)

    @classmethod
    def _apply_clarification_policy(cls, query: str, decision: IntentDecision) -> IntentDecision:
        values = {**(decision.metadata or {}), **(decision.filters or {})}
        norm = " ".join(str(query or "").lower().split())
        missing = [str(i)[:64] for i in decision.missing_fields[:12] if str(i).strip()]
        add = lambda n: missing.append(n) if n not in missing else None
        intent = decision.intent.value
        if intent == IntentType.IP_LOCATION.value and not cls._has_field(values, "ip"): add("ip")
        elif intent == IntentType.MAC_LOCATION.value and not cls._has_field(values, "mac"): add("mac")
        elif intent == IntentType.DEVICE_SEARCH.value:
            if not cls._has_field(values, "device_id", "device_identifier", "device_name", "site", "role", "vendor") and any(m in norm for m in ("查询", "查找", "哪台", "search", "find")): add("device_or_scope")
        elif intent == IntentType.ALARM_SEARCH.value:
            laf = extract_alert_filters(query)
            for k, v in laf.items(): values.setdefault(k, v)
            if laf: decision = decision.model_copy(update={"filters": {**(decision.filters or {}), **laf}})
            if not cls._has_field(values, "alarm_id", "device_id", "device_identifier", "site", "time_range", "status"): add("device_or_time_range")
            if any(m in norm for m in ("今天", "昨天", "最近", "过去", "时间", "本周")) and not cls._has_field(values, "time_range", "status"): add("time_range")
        elif intent in {IntentType.CONFIG_SEARCH.value, IntentType.TROUBLESHOOTING.value}:
            if not cls._has_field(values, "device_id", "device_identifier", "device_name", "site"): add("device_id")
            if any(m in norm for m in ("接口", "端口", "interface", "port")) and not cls._has_field(values, "interface"): add("interface")
            if any(m in norm for m in ("协议", "protocol", "ospf", "bgp", "vlan", "stp", "lldp", "lacp")) and not cls._has_field(values, "protocol", "feature"): add("protocol")
            if intent == IntentType.TROUBLESHOOTING.value:
                if any(m in norm for m in ("指标", "丢包", "延迟", "时延", "利用率", "cpu", "内存", "带宽", "metric", "latency", "packet loss")) and not cls._has_field(values, "metric", "feature", "symptom", "problem"): add("metric")
                if not cls._has_field(values, "symptom", "problem", "feature", "metric", "protocol") and not any(m in norm for m in ("故障", "异常", "告警", "down", "error", "timeout", "失败")): add("symptom_or_metric")
        if any(m in norm for m in ("执行", "下发", "修改", "变更", "apply", "execute", "commit")) and not cls._has_field(values, "action", "command", "request_type"): add("action")
        inferred_risk = cls._infer_risk_level(query)
        if inferred_risk in {IntentRiskLevel.R3, IntentRiskLevel.R4}:
            add("confirmation")
            decision = decision.model_copy(update={"risk_level": inferred_risk, "requires_confirmation": True})
        question = str(decision.clarification_question or "").strip()[:1000] or None
        if missing: question = _CLARIFICATION_QUESTIONS.get(missing[0], question or "请补充继续处理所需的信息。")
        if not missing and not decision.needs_clarification: return decision
        return decision.model_copy(update={"missing_fields": missing[:12], "needs_clarification": bool(missing) or decision.needs_clarification, "clarification_question": question})

    @staticmethod
    def _failure_message(parse_status: str) -> str:
        return _FAILURE_MESSAGES.get(parse_status, "意图识别未完成，未执行任何设备操作。请稍后重试。")

    def _legacy_result(self, query: str, decision: IntentDecision, *, parse_status: str, parse_error_code: Optional[str] = None) -> Dict[str, Any]:
        intent = decision.intent.value
        res: Dict[str, Any] = {"intent": intent, "filters": _safe_mapping(decision.filters, _INTENT_FILTER_KEYS), "parse_status": parse_status, "intent_prompt_version": INTENT_PROMPT_VERSION, **self._structured_fields(decision)}
        if parse_error_code: res["parse_error_code"] = parse_error_code
        if intent == IntentType.KNOWLEDGE.value:
            det = self.parse_knowledge_metadata(query)
            for k, v in _safe_mapping(decision.metadata or decision.filters, _KNOWLEDGE_METADATA_KEYS).items():
                if v not in (None, "", [], {}): det[k] = v
            res.update({"knowledge_intent": det, "metadata": det, "filters": det, **det})
        elif decision.metadata:
            res["metadata"] = _safe_mapping(decision.metadata, _KNOWLEDGE_METADATA_KEYS)
        return res

    def _safe_fallback(self, query: str, *, parse_status: str, error_code: Optional[str] = None, route_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        risk = self._infer_risk_level(query)
        req_c = risk == IntentRiskLevel.R3
        decision = IntentDecision(intent=IntentType.GENERAL_QA, filters={"keyword": query}, confidence=0.0, needs_clarification=req_c, missing_fields=["confirmation"] if req_c else [], clarification_question="为避免误操作，请明确目标设备、变更内容，并确认是否需要执行。" if req_c else None, risk_level=risk)
        res = self._legacy_result(query, decision, parse_status=parse_status, parse_error_code=error_code)
        res["parse_failure"] = {"status": parse_status, "message": self._failure_message(parse_status), "error_code": str(error_code or "AI_INTENT_PARSE_FAILED")[:64]}
        if (sr := _safe_route_metadata(route_meta)):
            res["provider_route"], res["provider_attempted"] = sr, bool(sr.get("external_egress"))
        logger.warning("Intent parsing degraded status=%s code=%s", str(parse_status)[:48], str(error_code or "AI_INTENT_PARSE_FAILED")[:64])
        return res

    async def _chat_intent(self, messages: list[Dict[str, str]], *, user_id: Optional[str], route_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await llm_gateway.chat(scene="natural_query", messages=messages, max_tokens=INTENT_MAX_OUTPUT_TOKENS, response_format={"type": "json_object"}, user_id=user_id, route_meta=route_meta)

    async def parse_intent(self, query: str, user_id: Optional[str] = None) -> Dict[str, Any]:
        det: IntentDecision | None = _deterministic_identifier_intent(query)
        if det is None and is_alert_aggregation_query(query): det = IntentDecision(intent=IntentType.ALARM_SEARCH, filters=extract_alert_filters(query), confidence=1.0)
        elif det is None and is_asset_analysis_query(query): det = IntentDecision(intent=IntentType.ASSET_ANALYSIS, filters=extract_asset_filters(query), confidence=1.0)
        elif det is None: det = self._deterministic_high_risk_decision(query)
        if det is None and self.is_knowledge_query(query):
            meta = self.parse_knowledge_metadata(query)
            det = IntentDecision(intent=IntentType.KNOWLEDGE, filters=meta, metadata=meta, confidence=1.0)
        if det is not None:
            ai_metrics.intent_observed("deterministic", det.intent.value)
            return self._legacy_result(query, det, parse_status="deterministic")
        messages = [{"role": "system", "content": _INTENT_SYS_PROMPT}, {"role": "user", "content": f"User Query: {query}"}]
        route_meta: Dict[str, Any] = {}
        try:
            response = await self._chat_intent(messages, user_id=user_id, route_meta=route_meta)
        except Exception as err:
            code = self._error_code(err)
            if (local := _classification_denied_local_intent(query, code)) is not None:
                ai_metrics.intent_observed("classification_local", local.intent.value)
                return self._legacy_result(query, local, parse_status="classification_local_fallback")
            ai_metrics.intent_observed("provider_error", "general_qa")
            return self._safe_fallback(query, parse_status="provider_error", error_code=code, route_meta=route_meta)
        try:
            decision = self._parse_decision(response.get("content", "") if isinstance(response, dict) else "")
        except (ValidationError, ValueError, TypeError) as err:
            ai_metrics.intent_observed("schema_retry_started", "unknown")
            retry_msgs = [dict(m) for m in messages] + [{"role": "user", "content": self._validation_feedback(err)}]
            try:
                retry_resp = await self._chat_intent(retry_msgs, user_id=user_id, route_meta=route_meta)
                decision = self._apply_clarification_policy(query, self._parse_decision(retry_resp.get("content", "") if isinstance(retry_resp, dict) else ""))
            except (ValidationError, ValueError, TypeError) as rerr:
                ai_metrics.intent_observed("schema_retry_failed", "general_qa")
                return self._safe_fallback(query, parse_status="schema_retry_failed", error_code=self._error_code(rerr), route_meta=route_meta)
            except Exception as rerr:
                ai_metrics.intent_observed("provider_error", "general_qa")
                return self._safe_fallback(query, parse_status="schema_retry_provider_error", error_code=self._error_code(rerr), route_meta=route_meta)
            ai_metrics.intent_observed("schema_retry_succeeded", decision.intent.value)
            return self._legacy_result(query, decision, parse_status="schema_retry_succeeded")
        decision = self._apply_clarification_policy(query, decision)
        ai_metrics.intent_observed("llm_success", decision.intent.value)
        return self._legacy_result(query, decision, parse_status="llm_success")

intent_parser = IntentParser()
