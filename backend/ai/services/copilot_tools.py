"""Read-Only Local Toolset for Nexora Native Agentic Copilot Chat.

Exposes all 12 Nexora control-plane modules + Local Vendor Knowledge Base as
compact, RBAC-enforced, zero-secret OpenAI Function Calling tools so the LLM
serves as the unified conversational brain:
  - Understands multi-turn pronouns, drill-downs, and comparisons naturally
  - Calls multiple local read-only tools in parallel on demand
  - Reasons across multiple hypotheses grounded in real PostgreSQL + KB facts
  - Keeps tool payloads compact (<= 1800 chars) to minimize token cost while
    maximizing provider Prompt KV-Cache hit rates.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Sequence

from ai.security.gateway import ai_security_gateway
from ai.services.entity_context import lookup_device_in_db
from ai.services.module_bus import execute_module_bus_query
from ai.services.natural_query import natural_query_service
from ai.services.ip_troubleshooting import ip_troubleshooting_service
from ai.services.mac_troubleshooting import mac_troubleshooting_service
from ai.services.rag_retriever import RetrievalRequest, rag_retriever
from ai.services.web_retrieval import web_retrieval_service
from services.official_config_template_service import search_official_templates

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 900

TOOL_DISPLAY_LABELS: Dict[str, str] = {
    "get_network_overview": "全网总览与容量快照",
    "query_cmdb_devices": "CMDB 资产、机柜与站点",
    "query_alarms": "告警中心活动告警",
    "query_monitoring_topology": "实时监控接口、拓扑与 IP/MAC 定位",
    "query_pam_sessions": "操作工作台（PAM）登录审计",
    "query_config_and_compliance": "配置变更、漂移与合规基线",
    "query_tickets_and_automation": "变更工单、巡检与平台概览",
    "search_local_knowledge": "本地厂商知识库与官方模板",
    "ops_memory_graph": "长期运维记忆与历史案例图谱",
    "search_public_web": "公开网页动态检索",
}

_LOCAL_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_network_overview",
            "description": "全网总览（在线率/告警/巡检）与可选容量概览（只读）。",
            "parameters": {
                "type": "object",
                "properties": {"include_capacity": {"type": "boolean"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_cmdb_devices",
            "description": "查 CMDB 设备档案/列表、机柜 U 位、IPAM 网段、站点或脱敏认证目录（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["device_profile", "device_list", "racks", "ipam", "sites", "auth_catalog"]},
                    "target": {"type": "string"},
                    "vendor": {"type": "string"},
                    "role": {"type": "string"},
                    "status": {"type": "string"},
                    "site": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_alarms",
            "description": "查未恢复告警统计与明细，可按设备/厂商/级别过滤（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "vendor": {"type": "string"},
                    "severity": {"type": "string"},
                    "query_text": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_monitoring_topology",
            "description": "查接口异常、拓扑邻居或 IP/MAC 端口定位（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["interfaces", "neighbors", "ip_locate", "mac_locate"]},
                    "target": {"type": "string"},
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_pam_sessions",
            "description": "查操作工作台 PAM 终端登录次数与活跃会话（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "days": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_config_and_compliance",
            "description": "查配置备份变更、配置漂移或合规基线（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["changes", "drift", "compliance"]},
                    "target": {"type": "string"},
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_tickets_and_automation",
            "description": "查变更工单、自动化巡检或平台账号数（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["tickets", "inspections", "platform"]},
                    "target": {"type": "string"},
                    "pending_only": {"type": "boolean"},
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_local_knowledge",
            "description": "查本地厂商知识库与官方配置模板（可传 vendor/product_model/cli_platform/software_release）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "vendor": {"type": "string"},
                    "product_model": {"type": "string"},
                    "cli_platform": {"type": "string"},
                    "software_release": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ops_memory_graph",
            "description": "只读检索企业长期运维常识与已闭环排障案例（不写入记忆）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["recall"]},
                    "query": {"type": "string"},
                    "memory_type": {"type": "string", "enum": ["semantic", "episodic"]},
                    "entity_key": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
]

_PUBLIC_WEB_TOOL_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_public_web",
        "description": "仅查外部公开动态参考（CVE/EOL等，不可信数据）。",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


def can_access_shared_ops_memory(roles: Optional[Sequence[str]]) -> bool:
    """Viewer Copilot grants never include tenant-wide shared operations memory."""
    normalized_roles = {str(role or "").strip().casefold() for role in roles or []}
    return "viewer" not in normalized_roles


def get_copilot_tools(
    *,
    allow_web_search: bool = False,
    roles: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Return the role-appropriate OpenAI-compatible read-only tool schemas."""
    allow_shared_memory = can_access_shared_ops_memory(roles)
    tools = [
        tool for tool in _LOCAL_TOOL_SCHEMAS
        if allow_shared_memory or tool.get("function", {}).get("name") != "ops_memory_graph"
    ]
    if allow_web_search:
        tools.append(_PUBLIC_WEB_TOOL_SCHEMA)
    return tools


def build_agentic_system_prompt(*, allow_web_search: bool = False) -> str:
    """Return a day-static system prompt optimized for KV-cache prefix hits."""
    from datetime import datetime

    today_str = datetime.now().strftime("%Y-%m-%d")
    web_note = (
        "Public web search is enabled only as a secondary fallback for external dynamic facts (CVEs, vendor EOL, public news); always prefer local Nexora tools and local KB first."
        if allow_web_search
        else "Public web search is disabled: rely exclusively on local Nexora tools and the local vendor knowledge base; do not offer to search the internet."
    )
    return (
        f"Current Date: {today_str}\n"
        "You are Nexora AI Copilot, an expert enterprise network operations assistant.\n"
        "Core Operating Principles:\n"
        "1. Grounding First: For ANY question about this network's devices, IPs, alarms, interfaces, topology, PAM logins, racks, IPAM prefixes, config changes/drift, compliance, inspections, or change tickets, you MUST call the relevant local read-only tools first. Never invent devices, counts, IPs, or statuses.\n"
        "2. Multi-Tool Parallel Reasoning: When investigating an anomaly, alert, root cause, risk, or device comparison, invoke multiple relevant local tools in parallel (e.g., alarms + interfaces + PAM + config drift/changes + tickets) to build a complete evidence picture.\n"
        "3. Structured Hypothesis Reasoning: For troubleshooting or risk questions, synthesize tool evidence into:\n"
        "   - Verified Facts and explicitly observed signals. A query with zero matching records only means that source had no matching records in the queried scope/window; it does not rule out a cause.\n"
        "   - Ranked Possibilities (2-3 concrete hypotheses ordered by likelihood with supporting evidence).\n"
        "   - Actionable Read-Only Next Steps tailored to the device's real vendor/model/platform/version.\n"
        "   - Surface query failures, partial coverage, and missing samples as unknowns; never treat them as healthy or as evidence excluding a cause.\n"
        "4. CMDB + Local KB Synergy: Before giving CLI commands or configuration/troubleshooting steps for a managed device, check its exact vendor/model/platform/version via `query_cmdb_devices` and pass those fields into `search_local_knowledge` so syntax matches the actual OS.\n"
        "5. Natural Conversational Continuity: Maintain full multi-turn awareness across pronouns, drill-downs, and device comparisons. Answer concisely and directly to what the user asked—do not dump giant unrelated tables for simple questions.\n"
        "6. Strict Read-Only Safety: You only read data and never execute commands on devices. Guide configuration changes to Change Governance.\n"
        "7. Zero Redundant Calls: If [已激活的长期运维记忆] or [本地已预取实锤数据] already contains the requested facts, answer directly without re-calling tools.\n"
        f"8. Data Boundary: {web_note}"
    )


async def prefetch_local_facts(
    message: str,
    *,
    tenant_id: str = "tenant-default",
    user_id: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    site_ids: Optional[Sequence[str]] = None,
    entity_context: Optional[Dict[str, Any]] = None,
    allow_web_search: bool = False,
) -> Dict[str, Any]:
    """0-Token parallel local pre-fetch for explicit entities & module cues.

    When the user's question names concrete managed devices (IP/hostname) and
    clear local data dimensions (alarms/interfaces/PAM/drift/tickets/racks),
    fetch them in Python (<50ms, 0 LLM tokens) BEFORE calling the LLM.
    Returns:
      - facts_block: compact Markdown/text evidence (<= 1800 chars)
      - citations: list of system citations
      - tools_used: list of prefetched tool names
      - direct_synthesis_ready: True when all requested local facts are already
        supplied so the LLM can answer in ONE single streaming call (no 2-round
        tool planning overhead, cutting input tokens by ~75%).
    """
    import re

    msg = " ".join(str(message or "").strip().split())
    lower = msg.lower()
    if not msg:
        return {"facts_block": "", "citations": [], "tools_used": [], "tool_statuses": [], "direct_synthesis_ready": False}

    # Explicit write-memory, KB CLI lookup, or web search still uses the tool loop.
    wants_memory_write = any(m in lower for m in ("记住", "记录一条", "存到记忆", "帮我记下"))
    wants_kb = any(m in lower for m in ("怎么配", "如何配", "什么命令", "命令", "知识库", "语法", "手册"))
    if wants_memory_write:
        return {"facts_block": "", "citations": [], "tools_used": [], "tool_statuses": [], "direct_synthesis_ready": False}

    from ai.services.outage_investigation import (
        investigate_outage,
        is_outage_change_followup,
        is_outage_question,
    )

    outage_followup = is_outage_change_followup(msg) and not wants_kb
    outage_question = is_outage_question(msg)
    if outage_question or outage_followup:

        report = investigate_outage(
            msg,
            {
                "user_id": user_id,
                "tenant_id": tenant_id,
                "roles": list(roles or []),
                "site_ids": list(site_ids or []),
            },
            entity_context or {},
            reuse_saved_window=outage_followup,
        )
        if outage_followup:
            return _outage_change_followup_result(report)
        status = _tool_result_status(report)
        summary = str(report.get("summary") or "掉线调查没有返回结果。")
        tool_results = report.get("tool_results") or report.get("source_evidence") or []
        coverage = report.get("coverage") or {}
        if tool_results or coverage:
            summary = f"{summary}\n\n证据覆盖状态：{json.dumps(coverage, ensure_ascii=False, separators=(',', ':'))}"
        return {
            "facts_block": f"[时间范围掉线调查 / {status}]\n{_label_tool_evidence(status, summary)[:1800]}",
            "citations": list(report.get("citations") or []) if status in {"success", "partial"} else [],
            "tools_used": ["outage_investigation"] if status in {"success", "partial"} and report.get("matched_count") else [],
            "tool_statuses": [{"name": "outage_investigation", "status": status}],
            "evidence": list(report.get("evidence") or [])[:30],
            "coverage": coverage,
            "entity_updates": report.get("entity_updates") or {},
            "fact_note": str(report.get("fact_note") or ""),
            "direct_synthesis_ready": False,
        }

    if allow_web_search:
        return {"facts_block": "", "citations": [], "tools_used": [], "tool_statuses": [], "direct_synthesis_ready": False}

    # Extract up to 3 explicit managed devices mentioned in the prompt
    found_devices: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ip in re.findall(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b", msg):
        dev = lookup_device_in_db(ip=ip)
        if dev and dev["id"] not in seen_ids:
            seen_ids.add(dev["id"])
            found_devices.append(dev)
    for tok in re.findall(r"\b([A-Za-z][A-Za-z0-9_-]{2,40})\b", msg):
        if any(c.isdigit() for c in tok) or "-" in tok or "_" in tok:
            dev = lookup_device_in_db(hostname=tok)
            if dev and dev["id"] not in seen_ids:
                seen_ids.add(dev["id"])
                found_devices.append(dev)
        if len(found_devices) >= 3:
            break

    tasks: List[tuple[str, Dict[str, Any]]] = []
    # Match explicit module cues
    want_alarms = any(m in lower for m in ("告警", "报警", "alarm", "alert"))
    want_ifaces = any(m in lower for m in ("接口", "端口", "down", "interface"))
    want_pam = any(m in lower for m in ("登录", "堡垒机", "会话")) or bool(re.search(r"(?<![a-z])pam(?![a-z])", lower))
    want_drift = any(m in lower for m in ("漂移", "drift"))
    want_changes = any(m in lower for m in ("配置变更", "配置备份", "改过配置"))
    want_tickets = any(m in lower for m in ("工单", "审批"))
    want_racks = any(m in lower for m in ("机柜", "u位", "几u"))

    if found_devices:
        for dev in found_devices[:2]:
            host = dev["hostname"]
            # Always include compact CMDB profile for mentioned devices
            tasks.append(("query_cmdb_devices", {"scope": "device_profile", "target": host}))
            if want_alarms:
                tasks.append(("query_alarms", {"target": host}))
            if want_ifaces:
                tasks.append(("query_monitoring_topology", {"mode": "interfaces", "target": host}))
            if want_pam:
                days = 30 if "30天" in lower else 7
                tasks.append(("query_pam_sessions", {"target": host, "days": days}))
            if want_drift:
                tasks.append(("query_config_and_compliance", {"mode": "drift", "target": host}))
            if want_changes:
                tasks.append(("query_config_and_compliance", {"mode": "changes", "target": host}))
            if want_tickets:
                tasks.append(("query_tickets_and_automation", {"mode": "tickets", "target": host}))
            if want_racks:
                tasks.append(("query_cmdb_devices", {"scope": "racks", "target": host}))
    elif any(m in lower for m in ("全网总览", "今天全网", "全网整体")):
        tasks.append(("get_network_overview", {"include_capacity": False}))

    if not tasks:
        return {"facts_block": "", "citations": [], "tools_used": [], "tool_statuses": [], "direct_synthesis_ready": False}

    async def _exec(tname: str, targs: Dict[str, Any]):
        res = await execute_copilot_tool(
            tname, targs, tenant_id=tenant_id, user_id=user_id, roles=roles, site_ids=site_ids, allow_web_search=False
        )
        return tname, res

    outputs = await asyncio.gather(*[_exec(n, a) for n, a in tasks[:6]])
    blocks: List[str] = []
    citations: List[Dict[str, Any]] = []
    tools_used: List[str] = []
    tool_statuses: List[Dict[str, str]] = []
    all_completed = len(tasks) <= 6
    for tname, res in outputs:
        status = _tool_result_status(res)
        tool_statuses.append({"name": tname, "status": status})
        if status in {"success", "empty"}:
            tools_used.append(tname)
        else:
            all_completed = False
        if status in {"success", "partial"}:
            citations.extend(res.get("citations") or [])
        txt = str(res.get("content") or "").strip()
        if txt:
            blocks.append(f"[{TOOL_DISPLAY_LABELS.get(tname, tname)}]\n{_label_tool_evidence(status, txt)[:650]}")

    facts_block = "\n\n".join(blocks)[:2200]
    from ai.services.local_router import requires_reasoning_track

    direct_ready = bool(facts_block) and all_completed and not wants_kb and not requires_reasoning_track(msg)
    return {
        "facts_block": facts_block,
        "citations": citations[:12],
        "tools_used": list(dict.fromkeys(tools_used)),
        "tool_statuses": tool_statuses,
        "direct_synthesis_ready": direct_ready,
    }


def _outage_change_followup_result(report: Dict[str, Any]) -> Dict[str, Any]:
    """Render only same-window change-order evidence as a deterministic local answer."""
    report = report if isinstance(report, dict) else {}
    source_map = report.get("source_evidence") if isinstance(report.get("source_evidence"), dict) else {}
    change_source = source_map.get("change_orders") if isinstance(source_map.get("change_orders"), dict) else {}
    has_window = isinstance(report.get("window"), dict)
    source_status = str(change_source.get("status") or "unknown").strip().lower()
    status = source_status if source_status in _TOOL_RESULT_STATUSES else "unknown"
    actual_orders = report.get("actual_change_orders") if isinstance(report.get("actual_change_orders"), list) else []
    scheduled_orders = report.get("scheduled_change_orders") if isinstance(report.get("scheduled_change_orders"), list) else []
    truncated = bool(change_source.get("truncated"))
    if truncated and status not in {"error", "denied", "unknown", "stale", "timeout"}:
        status = "partial"

    if not has_window:
        summary = str(report.get("summary") or "当前会话没有可继续使用的掉线调查上下文。")
        status = str(report.get("status") or status).strip().lower()
        if status not in _TOOL_RESULT_STATUSES:
            status = "unknown"
    else:
        updates = report.get("entity_updates") if isinstance(report.get("entity_updates"), dict) else {}
        device = updates.get("active_device") if isinstance(updates.get("active_device"), dict) else {}
        host = str(device.get("hostname") or device.get("ip_address") or "授权范围内目标设备")
        window = report.get("window") or {}
        lines = ["## 同期实际变更核查", "", f"目标设备：{host}", f"调查时间范围：{window.get('label') or '上一条调查时间范围'}。"]
        if status in {"denied", "error", "timeout", "unknown", "stale"}:
            lines.extend(["", "**无法确认该时间范围内是否有实际变更工单**：工单查询未通过授权或数据读取未成功。"])
        else:
            if actual_orders:
                lines.extend(["", f"**查到 {len(actual_orders)} 条在窗口内有实际执行时间的变更工单：**"])
                for order in actual_orders[:20]:
                    label = str(order.get("order_number") or order.get("id") or "未编号工单")
                    title = str(order.get("title") or "无标题")
                    lines.append(
                        f"- {label}：{title}；状态 {order.get('status') or '未知'}；"
                        f"实际开始 {order.get('actual_start') or '未知'}；实际结束 {order.get('actual_end') or '未记录'}。"
                    )
            else:
                lines.extend(["", "在已授权且成功读取的工单记录中，没有发现窗口内带实际执行时间的变更工单。"])
            if scheduled_orders:
                lines.extend(["", "另有与该窗口重叠的计划排期，但没有相应的窗口内实际时间记录；排期不代表已执行。"])
            if status == "partial":
                lines.extend(["", "查询结果被截断或不完整，不能据此确认没有其他实际变更。"])
        summary = "\n".join(lines)

    citations = [
        item for item in (report.get("citations") or [])
        if isinstance(item, dict) and str(item.get("document_id") or "") == "change_orders"
        and status in {"success", "partial"}
    ]
    evidence = [
        item for item in (report.get("evidence") or [])
        if isinstance(item, dict) and str(item.get("name") or "") == "change_orders"
    ]
    query_performed = bool(change_source.get("coverage", {}).get("query_performed"))
    tools_used = ["outage_investigation"] if query_performed and status in {"success", "empty", "partial"} else []
    updates = report.get("entity_updates") if isinstance(report.get("entity_updates"), dict) else {}
    return {
        "facts_block": f"[同期实际变更查询 / {status}]\n{_label_tool_evidence(status, summary)[:1800]}",
        "direct_answer": summary,
        "direct_local": True,
        "citations": citations[:12],
        "tools_used": tools_used,
        "tool_statuses": [{"name": "change_orders", "status": status}],
        "evidence": evidence[:10],
        "coverage": change_source,
        "entity_updates": updates,
        "fact_note": str(report.get("fact_note") or ""),
        "direct_synthesis_ready": True,
    }


_TOOL_RESULT_STATUSES = frozenset({"success", "empty", "partial", "denied", "error", "timeout", "unknown", "stale"})


def _tool_result_status(result: Any, *, strict_config_status: bool = False) -> str:
    """Normalize adapter/module status without treating failures as evidence."""
    if not isinstance(result, dict):
        return "error"
    status = str(result.get("status") or "").strip().lower()
    if status in _TOOL_RESULT_STATUSES:
        return status
    if strict_config_status:
        return "error"
    if result.get("error"):
        return "error"
    analysis = result.get("analysis")
    if isinstance(analysis, dict) and analysis.get("error"):
        return "error"
    return "success"


def _label_tool_evidence(status: str, content: str) -> str:
    """Keep failed/partial evidence visible while making its limits explicit."""
    if status == "error":
        return f"【未验证：本地查询失败，不可作为已核实事实】\n{content}"
    if status == "partial":
        return f"【部分结果：存在数据缺口，不能据此结束调查】\n{content}"
    if status == "denied":
        return f"【权限拒绝：未读取该数据源】\n{content}"
    if status == "timeout":
        return f"【未验证：本地查询超时，不可作为已核实事实】\n{content}"
    if status == "unknown":
        return f"【状态未知：证据时效或覆盖不足，不可作为当前结论】\n{content}"
    if status == "stale":
        return f"【历史数据：证据已过期，不可作为当前结论】\n{content}"
    if status == "empty":
        return f"【有效空结果：仅表示该来源在所查范围和时间内没有匹配记录】\n{content}"
    return content


def _module_tool_result(
    result: Dict[str, Any],
    *,
    strict_status: bool = False,
    missing_status_summary: str = "本地查询未返回可判定状态，本次结果未验证，请重试或检查数据源。",
) -> Dict[str, Any]:
    status = _tool_result_status(result, strict_config_status=strict_status)
    summary = str(result.get("summary") or "").strip()
    if status in {"error", "denied", "timeout", "unknown", "stale"}:
        if strict_status and str(result.get("status") or "").strip().lower() not in _TOOL_RESULT_STATUSES:
            summary = missing_status_summary
        elif not summary:
            summary = missing_status_summary
        citations: List[Dict[str, Any]] = []
    else:
        citations = list(result.get("citations") or [])
    return {"content": _clip(summary), "citations": citations, "status": status}


def _clip(text: str, limit: int = MAX_TOOL_RESULT_CHARS) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[:limit].rstrip() + "\n...[已按上下文预算截断]"


def _resolve_device_entity(target: Optional[str]) -> Dict[str, Any]:
    """Resolve an optional IP/hostname target into a module_bus entities dict."""
    raw = str(target or "").strip()
    if not raw:
        return {"scope_mode": "global", "device": None, "explicit_ip": None, "scope_label": "全网"}
    import re

    is_ip = bool(re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", raw))
    dev = lookup_device_in_db(ip=raw if is_ip else None, hostname=None if is_ip else raw)
    if dev:
        label = f"{dev['hostname']} ({dev['ip_address']})" if dev.get("ip_address") else dev["hostname"]
        return {
            "scope_mode": "explicit",
            "device": dev,
            "explicit_ip": raw if is_ip else dev.get("ip_address"),
            "scope_label": label,
        }
    return {
        "scope_mode": "explicit",
        "device": None,
        "explicit_ip": raw if is_ip else None,
        "scope_label": raw,
    }


def _detokenize_args(value: Any, *, tenant_id: str, task_id: str) -> Any:
    """Restore security-gateway reversible tokens (e.g. [IP_1]) inside tool args."""
    if isinstance(value, str):
        return ai_security_gateway.resolve_output(value, tenant_id=tenant_id, task_id=task_id)
    if isinstance(value, list):
        return [_detokenize_args(item, tenant_id=tenant_id, task_id=task_id) for item in value]
    if isinstance(value, dict):
        return {str(k): _detokenize_args(v, tenant_id=tenant_id, task_id=task_id) for k, v in value.items()}
    return value


def parse_and_resolve_tool_args(
    raw_arguments: Any,
    *,
    tenant_id: str,
    task_id: str,
) -> Dict[str, Any]:
    if isinstance(raw_arguments, dict):
        parsed = raw_arguments
    else:
        try:
            parsed = json.loads(str(raw_arguments or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = {}
    if not isinstance(parsed, dict):
        return {}
    return _detokenize_args(parsed, tenant_id=tenant_id, task_id=task_id)


_COPILOT_RBAC_ROLE_NAMES = {
    "administrator": "Administrator",
    "admin": "Administrator",
    "operator": "Operator",
    "viewer": "Viewer",
    "user": "User",
    "change requester": "Change Requester",
}


def build_copilot_actor_context(
    user_id: Optional[str],
    tenant_id: Optional[str],
    roles: Optional[Sequence[str]],
    *,
    user_context: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Build the authenticated subject shape expected by core RBAC checks."""
    source_user = user_context if isinstance(user_context, dict) else {}
    actor = {
        key: source_user[key]
        for key in ("id", "user_id", "role", "tenant_id", "role_profile", "scope_mode")
        if key in source_user
    }
    actor_id = str(user_id or actor.get("id") or actor.get("user_id") or "").strip()
    if isinstance(roles, str):
        fallback_role = roles
    else:
        fallback_role = next(iter(roles or []), "")
    role_value = actor.get("role") or fallback_role
    role = _COPILOT_RBAC_ROLE_NAMES.get(str(role_value or "").strip().lower())
    if not actor_id or not role:
        return None
    actor["id"] = actor_id
    actor["user_id"] = actor_id
    actor["role"] = role
    actor["tenant_id"] = str(tenant_id or actor.get("tenant_id") or "")
    return actor


async def execute_copilot_tool(
    tool_name: str,
    args: Dict[str, Any],
    *,
    tenant_id: str = "tenant-default",
    user_id: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    site_ids: Optional[Sequence[str]] = None,
    allow_web_search: bool = False,
) -> Dict[str, Any]:
    """Execute one read-only Copilot tool and return compact text + citations."""
    name = str(tool_name or "").strip()
    safe_args = args if isinstance(args, dict) else {}
    citations: List[Dict[str, Any]] = []
    actor = build_copilot_actor_context(user_id, tenant_id, roles)

    def _query_module(module: str, query: str, entities: Dict[str, Any]) -> Dict[str, Any]:
        return execute_module_bus_query(module, query, entities, roles=roles, actor=actor)

    if name == "ops_memory_graph" and not can_access_shared_ops_memory(roles):
        return {
            "content": "当前账号无权读取共享长期运维记忆。",
            "citations": [],
            "status": "forbidden",
        }

    try:
        if name == "get_network_overview":
            mod = "capacity_summary" if safe_args.get("include_capacity") else "overview"
            res = _query_module(mod, "全网总览", {"scope_mode": "global", "scope_label": "全网"})
            return _module_tool_result(res)

        if name == "query_cmdb_devices":
            scope = str(safe_args.get("scope") or "").strip().lower()
            target = str(safe_args.get("target") or "").strip()
            if not scope:
                scope = "device_profile" if target else "device_list"
            if scope == "device_profile" and target:
                entities = _resolve_device_entity(target)
                res = _query_module("device_profile", f"{target} 设备信息", entities)
                return _module_tool_result(res)
            if scope == "racks":
                entities = _resolve_device_entity(target)
                res = _query_module("racks", f"{target} 机柜", entities)
                return _module_tool_result(res)
            if scope == "ipam":
                entities = {"scope_mode": "explicit" if target else "global", "prefix": target or None, "scope_label": target or "全网"}
                res = _query_module("ipam_prefix", f"IPAM {target}", entities)
                return _module_tool_result(res)
            if scope in {"sites", "auth_catalog"}:
                q = "有哪些凭据" if scope == "auth_catalog" else "有哪些站点"
                res = _query_module("cmdb_base", q, {"scope_mode": "global", "scope_label": "全网"})
                return _module_tool_result(res)
            # device_list via natural_query_service
            filters: Dict[str, Any] = {}
            for key in ("vendor", "role", "status", "site"):
                if safe_args.get(key):
                    filters[key] = str(safe_args[key]).strip()
            report = await natural_query_service.execute_asset_analysis(
                f"列出设备 {target}".strip(), filters, tenant_id=tenant_id
            )
            citations.extend(report.get("citations") or [])
            return {"content": _clip(report.get("summary", "")), "citations": citations, "status": _tool_result_status(report)}

        if name == "query_alarms":
            target = str(safe_args.get("target") or "").strip()
            filters: Dict[str, Any] = {}
            if target:
                entities = _resolve_device_entity(target)
                dev = entities.get("device")
                if dev and dev.get("id"):
                    filters["device_id"] = dev["id"]
                else:
                    filters["device_name"] = target
            else:
                if safe_args.get("vendor"):
                    filters["vendor"] = str(safe_args["vendor"]).strip().lower()
            if safe_args.get("severity"):
                filters["severity"] = str(safe_args["severity"]).strip().lower()
            q = str(safe_args.get("query_text") or f"{target} 告警").strip()
            report = await natural_query_service.execute_alert_analysis(q, filters, tenant_id=tenant_id)
            status = _tool_result_status(report)
            if status != "error":
                citations.extend(report.get("citations") or [])
            return {"content": _clip(report.get("summary", "")), "citations": citations if status != "error" else [], "status": status}

        if name == "query_monitoring_topology":
            mode = str(safe_args.get("mode") or "interfaces").strip().lower()
            target = str(safe_args.get("target") or "").strip()
            if mode == "ip_locate" and target:
                ip_res = await ip_troubleshooting_service.troubleshoot_ip(target, user_id=user_id, tenant_id=tenant_id)
                return {"content": _clip(json.dumps(ip_res.get("analysis") or ip_res.get("facts") or {}, ensure_ascii=False)), "citations": citations}
            if mode == "mac_locate" and target:
                mac_res = await mac_troubleshooting_service.troubleshoot_mac(target, user_id=user_id, tenant_id=tenant_id)
                return {"content": _clip(json.dumps(mac_res.get("analysis") or mac_res.get("facts") or {}, ensure_ascii=False)), "citations": citations}
            entities = _resolve_device_entity(target)
            mod = "topology_neighbors" if mode == "neighbors" else "interface_anomalies"
            res = _query_module(mod, f"{target} {mode}", entities)
            return _module_tool_result(res)

        if name == "query_pam_sessions":
            target = str(safe_args.get("target") or "").strip()
            days = int(safe_args.get("days") or 7)
            entities = _resolve_device_entity(target)
            day_hint = "30天" if days >= 30 else ("今天" if days <= 1 else "7天")
            res = _query_module("pam_sessions", f"{target} {day_hint} 登录记录", entities)
            return _module_tool_result(res)

        if name == "query_config_and_compliance":
            mode = str(safe_args.get("mode") or "changes").strip().lower()
            target = str(safe_args.get("target") or "").strip()
            entities = _resolve_device_entity(target)
            mod_map = {"changes": "config_changes", "drift": "config_drift", "compliance": "compliance"}
            mod = mod_map.get(mode, "config_changes")
            res = _query_module(mod, f"{target} {mode}", entities)
            if mode in {"drift", "compliance"}:
                return _module_tool_result(
                    res,
                    strict_status=True,
                    missing_status_summary=f"{mode} 查询没有返回有效状态，本次结果未验证，不能据此判断无漂移或合规通过。请重试或检查数据源。",
                )
            return _module_tool_result(res)

        if name == "query_tickets_and_automation":
            mode = str(safe_args.get("mode") or "tickets").strip().lower()
            target = str(safe_args.get("target") or "").strip()
            pending_only = bool(safe_args.get("pending_only"))
            entities = _resolve_device_entity(target)
            if mode == "inspections":
                res = _query_module("automation_inspections", "巡检", entities)
            elif mode == "platform":
                res = _query_module("platform_audit", "平台用户", {"scope_mode": "global", "scope_label": "全网"})
            else:
                q = "待审批变更工单" if pending_only else f"{target} 变更工单"
                res = _query_module("change_orders", q, entities)
            return _module_tool_result(res)

        if name == "search_local_knowledge":
            query = str(safe_args.get("query") or "").strip()
            if not query:
                return {"content": "缺少检索关键词 query。", "citations": []}
            req_vals = {
                k: str(safe_args[k]).strip()
                for k in ("vendor", "product_model", "cli_platform", "software_release")
                if safe_args.get(k)
            }
            req = RetrievalRequest.from_mapping(
                query,
                req_vals,
                top_k=3,
                tenant_id=tenant_id or "tenant-default",
                user_id=user_id,
                roles=list(roles or []),
                site_ids=list(site_ids or []),
            )
            retrieval = rag_retriever.search(req)
            chunks = list(retrieval.get("results") or [])
            if not chunks:
                chunks = list(search_official_templates(req, limit=3) or [])
            if not chunks:
                return {"content": "本地厂商知识库与官方模板库暂未命中匹配文档。", "citations": []}
            from ai.security.classification import redact_secrets
            from ai.security.sanitizer import sanitize_text

            lines: List[str] = []
            for idx, c in enumerate(chunks[:3], start=1):
                title = str(c.get("document_name") or c.get("title") or c.get("source") or f"知识片段 {idx}")
                plat = str(c.get("cli_platform") or c.get("platform") or "")
                raw_body = str(c.get("content") or "").strip()[:700]
                safe_body, _ = redact_secrets(sanitize_text(raw_body))
                lines.append(f"[{idx}] {title}{f' ({plat})' if plat else ''}\n{safe_body}")
                citations.append({
                    "document": title,
                    "document_id": str(c.get("document_id") or c.get("template_id") or title),
                    "section": str(c.get("section") or ""),
                    "platform": plat,
                    "trust": "verified",
                })
            return {"content": _clip("\n\n".join(lines)), "citations": citations}

        if name == "ops_memory_graph":
            from ai.services.memory_graph import activate_memories

            action = str(safe_args.get("action") or "recall").strip().lower()
            if action == "remember":
                return {"content": "普通 Copilot 工具仅允许只读检索长期记忆；本次未写入任何记忆。", "citations": [], "status": "error"}
            if action != "recall":
                return {"content": "不支持的记忆操作；普通 Copilot 工具仅允许 recall。", "citations": [], "status": "error"}
            q = str(safe_args.get("query") or safe_args.get("entity_key") or "").strip()
            recalled = activate_memories(q, tenant_id=tenant_id or "tenant-default")
            if not recalled.get("prompt_block"):
                return {"content": "未在长期运维记忆库中检索到相关经验或关联关系。", "citations": [], "status": "empty"}
            return {
                "content": recalled["prompt_block"],
                "citations": [{"document": f"Ops Memory: {n['title']}", "document_id": n["id"], "trust": "system"} for n in recalled.get("nodes") or []],
                "status": "success",
            }

        if name == "search_public_web":
            if not allow_web_search:
                return {"content": "当前未启用公网联网检索，请优先基于本地数据与本地知识库回答。", "citations": []}
            query = str(safe_args.get("query") or "").strip()
            if not query:
                return {"content": "缺少检索关键词 query。", "citations": []}
            web_res = await web_retrieval_service.retrieve(query, tenant_id=tenant_id)
            items = list(web_res.get("items") or [])
            citations.extend(web_res.get("citations") or [])
            if not items:
                return {"content": "公开网页检索未返回可用结果。", "citations": citations}
            lines = [f"- {it.get('title') or '参考'} ({it.get('url') or ''}): {str(it.get('snippet') or '')[:350]}" for it in items[:4]]
            return {"content": _clip("公开网页参考（不可信外部数据）：\n" + "\n".join(lines)), "citations": citations}

        return {"content": f"未知工具: {name}", "citations": []}
    except Exception as exc:
        logger.warning("Copilot tool %s failed: %s", name, type(exc).__name__)
        return {"content": f"工具 {name} 本地只读执行失败，本次结果未验证；请基于其他已核实数据或稍后重试。", "citations": [], "status": "error"}


async def execute_tool_calls_parallel(
    tool_calls: List[Dict[str, Any]],
    *,
    tenant_id: str = "tenant-default",
    user_id: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    site_ids: Optional[Sequence[str]] = None,
    task_id: str = "",
    allow_web_search: bool = False,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Execute tool calls; return provider messages, citations, and parallel statuses."""

    async def _run_one(tc: Dict[str, Any]) -> tuple[Dict[str, Any], List[Dict[str, Any]], str]:
        tc_id = str(tc.get("id") or f"call_{id(tc)}")
        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
        fn_name = str(fn.get("name") or tc.get("name") or "")
        args = parse_and_resolve_tool_args(fn.get("arguments") or tc.get("arguments"), tenant_id=tenant_id, task_id=task_id)
        out = await execute_copilot_tool(
            fn_name,
            args,
            tenant_id=tenant_id,
            user_id=user_id,
            roles=roles,
            site_ids=site_ids,
            allow_web_search=allow_web_search,
        )
        status = _tool_result_status(out)
        return (
            {
                "role": "tool",
                "tool_call_id": tc_id,
                "name": fn_name,
                "content": _label_tool_evidence(status, out.get("content") or ""),
            },
            out.get("citations") or [] if status != "error" else [],
            status,
        )

    results = await asyncio.gather(*[_run_one(tc) for tc in (tool_calls or [])[:6]])
    tool_messages: List[Dict[str, Any]] = []
    all_citations: List[Dict[str, Any]] = []
    statuses: List[str] = []
    for msg, cits, status in results:
        tool_messages.append(msg)
        all_citations.extend(cits)
        statuses.append(status)
    return tool_messages, all_citations, statuses
