"""MCP-compatible Tool Registry wrapping Nexora's built-in read-only services.

Exposes:
1. Standard MCP tool descriptors (`tools/list`) and invocation (`tools/call`).
2. Dynamic Copilot slash-command catalog (`GET /api/ai/assistant/tools`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from ai.tools.read_only_tools import (
    tool_get_active_alarms,
    tool_get_device_neighbors,
    tool_search_ip,
    tool_search_mac,
)
from ai.services.web_retrieval import web_retrieval_service
from core.config import settings


@dataclass(frozen=True)
class MCPToolDefinition:
    name: str
    slash_command: str
    title: str
    description: str
    hint: str
    category: str
    risk_level: str
    prompt_template: str
    input_schema: Dict[str, Any]
    enable_web: bool = False
    handler: Optional[Callable[..., Any]] = None

    def to_mcp_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }

    def to_copilot_item(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "cmd": self.slash_command,
            "label": f"{self.slash_command} {self.title}",
            "title": self.title,
            "description": self.description,
            "hint": self.hint,
            "category": self.category,
            "risk_level": self.risk_level,
            "prompt_template": self.prompt_template,
            "enable_web": self.enable_web,
            "mcp_callable": self.handler is not None,
        }


def _call_ip_locate(args: Dict[str, Any], tenant_id: Optional[str]) -> Dict[str, Any]:
    ip = str(args.get("ip") or "").strip()
    if not ip:
        return {"error": "缺少参数 ip"}
    return tool_search_ip(ip, tenant_id=tenant_id)


def _call_mac_locate(args: Dict[str, Any], tenant_id: Optional[str]) -> Dict[str, Any]:
    mac = str(args.get("mac") or "").strip()
    if not mac:
        return {"error": "缺少参数 mac"}
    return tool_search_mac(mac, tenant_id=tenant_id)


def _call_device_neighbors(args: Dict[str, Any], tenant_id: Optional[str]) -> Dict[str, Any]:
    device_id = str(args.get("device_id") or "").strip()
    if not device_id:
        return {"error": "缺少参数 device_id"}
    return tool_get_device_neighbors(device_id, tenant_id=tenant_id)


def _call_active_alarms(args: Dict[str, Any], tenant_id: Optional[str]) -> Dict[str, Any]:
    device_id = str(args.get("device_id") or "").strip() or None
    return tool_get_active_alarms(device_id=device_id, tenant_id=tenant_id)


def _actor_roles(actor: Optional[Dict[str, Any]]) -> List[str]:
    role = str((actor or {}).get("role") or "").strip()
    return [role] if role else []


def _call_ipam_prefix(
    args: Dict[str, Any], tenant_id: Optional[str], actor: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    prefix = str(args.get("prefix") or "").strip()
    query = f"IPAM {prefix}" if prefix else "IPAM 网段"
    from ai.services.local_ops_queries import query_ipam_prefix_usage

    return query_ipam_prefix_usage(query, prefix_hint=prefix or None, actor=actor)


def _call_pam_sessions(
    args: Dict[str, Any], tenant_id: Optional[str], actor: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    device = str(args.get("device") or "").strip()
    from ai.services.module_bus import execute_module_bus_query

    return execute_module_bus_query(
        "pam_sessions", device or "全网登录记录", {"scope_label": device or "当前授权设备范围"},
        roles=_actor_roles(actor), actor=actor,
    )


def _call_racks(
    args: Dict[str, Any], tenant_id: Optional[str], actor: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    target = str(args.get("target") or "").strip()
    from ai.services.module_bus import execute_module_bus_query

    return execute_module_bus_query(
        "racks", target, {"scope_label": target or "当前授权设备范围"},
        roles=_actor_roles(actor), actor=actor,
    )


def _call_change_orders(
    args: Dict[str, Any], tenant_id: Optional[str], actor: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    query = str(args.get("query") or "变更工单")
    from ai.services.module_bus import execute_module_bus_query

    return execute_module_bus_query(
        "change_orders", query, {"scope_label": "当前授权设备范围"},
        roles=_actor_roles(actor), actor=actor,
    )


def _call_knowledge_search(
    args: Dict[str, Any],
    tenant_id: Optional[str],
    actor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"status": "error", "error_code": "QUERY_REQUIRED", "results": [], "citations": []}
    actor = actor if isinstance(actor, dict) else None
    user_id = str((actor or {}).get("id") or (actor or {}).get("user_id") or "").strip()
    role = str((actor or {}).get("role") or "").strip()
    role_values = [role] if role else []
    actor_roles = (actor or {}).get("roles") or []
    if isinstance(actor_roles, str):
        actor_roles = [actor_roles]
    elif not isinstance(actor_roles, (list, tuple, set)):
        actor_roles = []
    role_values.extend(
        str(value).strip()
        for value in actor_roles
        if str(value).strip()
    )
    role_profile = str((actor or {}).get("role_profile") or "").strip()
    if role_profile:
        role_values.append(role_profile)
    role_values = list(dict.fromkeys(role_values))
    actor_tenant = str((actor or {}).get("tenant_id") or "").strip()
    requested_tenant = str(tenant_id or "").strip()
    if not user_id or not role:
        return {"status": "denied", "error_code": "ACTOR_UNAVAILABLE", "results": [], "citations": []}
    if actor_tenant and requested_tenant and actor_tenant != requested_tenant:
        return {"status": "denied", "error_code": "TENANT_SCOPE_MISMATCH", "results": [], "citations": []}
    effective_tenant = actor_tenant or requested_tenant or "tenant-default"

    from ai.services import copilot_scope

    scope = copilot_scope.current_scope()
    if scope is None:
        return {"status": "denied", "error_code": "KNOWLEDGE_SCOPE_UNBOUND", "results": [], "citations": []}
    try:
        if scope.site_ids is not None:
            authorized_site_ids = sorted({str(site).strip() for site in scope.site_ids if str(site).strip()})
        else:
            scope_sql, scope_params = copilot_scope.device_predicate("d")
            where_sql = f"WHERE ({scope_sql})" if scope_sql else ""
            from database.core import get_db_connection

            with get_db_connection() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT NULLIF(BTRIM(COALESCE(d.site_id, '')), '') "
                    "FROM devices d " + where_sql + " ORDER BY 1",
                    tuple(scope_params),
                ).fetchall()
            authorized_site_ids = sorted({str(row[0]).strip() for row in rows if row and row[0]})
    except Exception as exc:
        return {
            "status": "error", "error_code": "KNOWLEDGE_SCOPE_RESOLUTION_FAILED",
            "results": [], "citations": [], "error_type": type(exc).__name__,
        }

    try:
        from ai.services.assistant import ai_assistant_service

        top_k_raw = args.get("top_k")
        try:
            top_k = max(1, min(int(top_k_raw or 5), 10))
        except (TypeError, ValueError):
            top_k = 5
        retrieval = ai_assistant_service.retrieve_knowledge(
            query,
            {"knowledge_scope": "enterprise"},
            tenant_id=effective_tenant,
            user_id=user_id,
            roles=role_values,
            site_ids=authorized_site_ids,
            context={"knowledge_scope": "enterprise"},
        )
    except Exception as exc:
        return {
            "status": "error", "error_code": "KNOWLEDGE_RETRIEVAL_FAILED",
            "results": [], "citations": [], "error_type": type(exc).__name__,
        }

    retrieval = retrieval if isinstance(retrieval, dict) else {}
    clarification = retrieval.get("clarification")
    if isinstance(clarification, dict) and clarification.get("required"):
        return {
            "status": "clarification_required", "results": [], "citations": [],
            "clarification": clarification,
        }
    debug = retrieval.get("debug") if isinstance(retrieval.get("debug"), dict) else {}
    quality = debug.get("quality") if isinstance(debug.get("quality"), dict) else {}
    if debug.get("error_code") or quality.get("error"):
        return {
            "status": "error", "error_code": str(debug.get("error_code") or "KNOWLEDGE_RETRIEVAL_FAILED"),
            "results": [], "citations": [],
        }

    from ai.security.sanitizer import sanitize_text

    items: List[Dict[str, Any]] = []
    citations: List[Dict[str, Any]] = []
    for raw in (retrieval.get("results") or [])[:top_k]:
        if not isinstance(raw, dict):
            continue
        document_id = str(raw.get("document_id") or "").strip()
        document_name = str(raw.get("document_name") or raw.get("name") or "本地知识片段").strip()
        trust = str(raw.get("source_trust_level") or raw.get("trust") or "untrusted")
        item = {
            "document_id": document_id,
            "document_name": document_name[:240],
            "section": str(raw.get("section") or "")[:240],
            "content": sanitize_text(str(raw.get("content") or ""))[:5000],
            "vendor": raw.get("vendor"),
            "platform": raw.get("platform") or raw.get("cli_platform"),
            "document_category": raw.get("document_category"),
            "trust": trust,
            "untrusted_data": True,
        }
        items.append(item)
        if document_id:
            citations.append({
                "document": document_name[:240],
                "document_id": document_id,
                "trust": trust,
                "source_type": raw.get("knowledge_source_type"),
            })
    return {
        "status": "success" if items else "empty",
        "provider": "local_rag",
        "knowledge_scope": "enterprise",
        "results": items,
        "citations": citations,
    }


async def _call_web_search(args: Dict[str, Any], tenant_id: Optional[str]) -> Dict[str, Any]:
    if not bool(getattr(settings, "AI_WEB_SEARCH_ENABLED", False)):
        return {"status": "disabled", "message": "联网检索未启用（AI_WEB_SEARCH_ENABLED=false）"}
    query = str(args.get("query") or "").strip()
    if not query:
        return {"error": "缺少参数 query"}
    return await web_retrieval_service.retrieve(query, tenant_id=tenant_id)


_BUILTIN_TOOLS: List[MCPToolDefinition] = [
    MCPToolDefinition(
        name="nexora_ip_locate",
        slash_command="/ip",
        title="定位目标 IP",
        description="查询指定 IP 地址在 CMDB 与 ARP 表中对应的交换机和端口（只读）",
        hint="/ip 10.0.0.1",
        category="network",
        risk_level="read_only",
        prompt_template="{args} 在哪台交换机哪个端口？",
        input_schema={
            "type": "object",
            "properties": {"ip": {"type": "string", "description": "要查询的 IPv4/IPv6 地址"}},
            "required": ["ip"],
        },
        handler=_call_ip_locate,
    ),
    MCPToolDefinition(
        name="nexora_mac_locate",
        slash_command="/mac",
        title="定位 MAC 地址",
        description="查询指定 MAC 地址所在的交换机、VLAN 与端口（只读）",
        hint="/mac aa:bb:cc:dd:ee:ff",
        category="network",
        risk_level="read_only",
        prompt_template="查询 MAC 地址 {args} 所在交换机和端口",
        input_schema={
            "type": "object",
            "properties": {"mac": {"type": "string", "description": "要查询的 MAC 地址"}},
            "required": ["mac"],
        },
        handler=_call_mac_locate,
    ),
    MCPToolDefinition(
        name="nexora_device_neighbors",
        slash_command="/neighbors",
        title="查询拓扑邻居",
        description="查询指定设备的 LLDP/CDP 拓扑邻居与互联端口（只读，0 Token）",
        hint="/neighbors core-sw-01",
        category="topology",
        risk_level="read_only",
        prompt_template="/neighbors {args}",
        input_schema={
            "type": "object",
            "properties": {"device_id": {"type": "string", "description": "设备 ID 或名称"}},
            "required": ["device_id"],
        },
        handler=_call_device_neighbors,
    ),
    MCPToolDefinition(
        name="nexora_active_alarms",
        slash_command="/alarms",
        title="查询活动告警",
        description="获取当前告警中心的活动告警列表，可按设备过滤（只读，0 Token）",
        hint="/alarms [设备ID]",
        category="monitoring",
        risk_level="read_only",
        prompt_template="/alarms {args}",
        input_schema={
            "type": "object",
            "properties": {"device_id": {"type": "string", "description": "可选设备 ID"}},
        },
        handler=_call_active_alarms,
    ),
    MCPToolDefinition(
        name="nexora_ipam_prefix",
        slash_command="/ipam",
        title="查询 IPAM 网段利用率",
        description="直接查询本地 PostgreSQL IPAM 网段已用/可用 IP 与利用率（只读，0 Token）",
        hint="/ipam 10.10.0.0/24",
        category="network",
        risk_level="read_only",
        prompt_template="/ipam {args}",
        input_schema={
            "type": "object",
            "properties": {"prefix": {"type": "string", "description": "可选 CIDR 网段，如 10.10.0.0/24"}},
        },
        handler=_call_ipam_prefix,
    ),
    MCPToolDefinition(
        name="nexora_interface_anomalies",
        slash_command="/interfaces",
        title="查询接口状态快照",
        description="查询全网或指定设备的接口 UP/DOWN 状态与异常端口（只读，0 Token）",
        hint="/interfaces S6850-1",
        category="monitoring",
        risk_level="read_only",
        prompt_template="/interfaces {args}",
        input_schema={
            "type": "object",
            "properties": {"device": {"type": "string", "description": "可选设备主机名"}},
        },
        handler=lambda args, tenant_id: __import__("ai.services.local_ops_queries", fromlist=["query_interface_anomalies"]).query_interface_anomalies(str(args.get("device") or ""), device_hint=args.get("device")),
    ),
    MCPToolDefinition(
        name="nexora_config_changes",
        slash_command="/changes",
        title="查询配置备份与变更",
        description="查询最近 7 天设备配置备份与变更记录（只读，0 Token）",
        hint="/changes [设备名]",
        category="monitoring",
        risk_level="read_only",
        prompt_template="/changes {args}",
        input_schema={
            "type": "object",
            "properties": {"device": {"type": "string", "description": "可选设备主机名"}},
        },
        handler=lambda args, tenant_id: __import__("ai.services.local_ops_queries", fromlist=["query_recent_config_changes"]).query_recent_config_changes(str(args.get("device") or ""), device_hint=args.get("device")),
    ),
    MCPToolDefinition(
        name="nexora_pam_sessions",
        slash_command="/pam",
        title="查询登录审计（PAM）",
        description="查询操作工作台（PAM）最近登录次数与终端会话审计（只读，0 Token）",
        hint="/pam [IP或设备名]",
        category="monitoring",
        risk_level="read_only",
        prompt_template="/pam {args}",
        input_schema={
            "type": "object",
            "properties": {"device": {"type": "string", "description": "可选目标设备 IP 或主机名"}},
        },
        handler=_call_pam_sessions,
    ),
    MCPToolDefinition(
        name="nexora_racks",
        slash_command="/racks",
        title="查询机柜与 U 位",
        description="查询设备所在机柜 U 位或机房剩余 U 位容量（只读，0 Token）",
        hint="/racks [设备或站点]",
        category="network",
        risk_level="read_only",
        prompt_template="/racks {args}",
        input_schema={
            "type": "object",
            "properties": {"target": {"type": "string", "description": "可选设备名或站点"}},
        },
        handler=_call_racks,
    ),
    MCPToolDefinition(
        name="nexora_change_orders",
        slash_command="/tickets",
        title="查询变更工单",
        description="查询待审批或设备关联的变更工单列表（只读，0 Token）",
        hint="/tickets [待审批/设备名]",
        category="monitoring",
        risk_level="read_only",
        prompt_template="/tickets {args}",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "可选筛选条件"}},
        },
        handler=_call_change_orders,
    ),
    MCPToolDefinition(
        name="nexora_knowledge_search",
        slash_command="/sop",
        title="检索本地 SOP",
        description="在本地知识库中检索运维 SOP、多厂商命令手册与排障指南（只读）",
        hint="/sop 变更规范",
        category="knowledge",
        risk_level="read_only",
        prompt_template="检索本地知识库 SOP：{args}",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词"},
                "top_k": {"type": "integer", "description": "返回条数（1-10）"},
            },
            "required": ["query"],
        },
        handler=_call_knowledge_search,
    ),
    MCPToolDefinition(
        name="nexora_config_generate",
        slash_command="/config",
        title="生成设备配置",
        description="基于多厂商规范生成带验证与回滚步骤的配置方案",
        hint="/config 华为 S6800 OSPF",
        category="assistant",
        risk_level="read_only",
        prompt_template="请生成配置：{args}",
        input_schema={
            "type": "object",
            "properties": {"requirement": {"type": "string", "description": "厂商、型号与配置需求"}},
            "required": ["requirement"],
        },
        handler=None,
    ),
    MCPToolDefinition(
        name="nexora_troubleshoot",
        slash_command="/troubleshoot",
        title="网络故障排查",
        description="针对路由、交换、链路或协议故障提供分步排查思路与只读检查命令",
        hint="/troubleshoot OSPF ExStart",
        category="assistant",
        risk_level="read_only",
        prompt_template="排查网络故障：{args}",
        input_schema={
            "type": "object",
            "properties": {"symptom": {"type": "string", "description": "故障现象或报错"}},
            "required": ["symptom"],
        },
        handler=None,
    ),
    MCPToolDefinition(
        name="nexora_web_search",
        slash_command="/web",
        title="联网实时查询",
        description="通过受控公开检索查询实时信息（天气、公告、最新版本等）",
        hint="/web 今天武汉天气",
        category="web",
        risk_level="read_only",
        prompt_template="{args}",
        enable_web=True,
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "要联网查询的问题"}},
            "required": ["query"],
        },
        handler=_call_web_search,
    ),
]


def list_mcp_tools() -> List[Dict[str, Any]]:
    """Return standard MCP tools/list descriptors for callable read-only tools."""
    return [tool.to_mcp_schema() for tool in _BUILTIN_TOOLS if tool.handler is not None]


def list_copilot_tools() -> List[Dict[str, Any]]:
    """Return full Copilot slash-command & MCP tool catalog."""
    return [tool.to_copilot_item() for tool in _BUILTIN_TOOLS]


async def call_mcp_tool(
    name: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    tenant_id: Optional[str] = None,
    actor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Invoke a registered read-only MCP tool by name."""
    import inspect

    target = next((t for t in _BUILTIN_TOOLS if t.name == name and t.handler is not None), None)
    if target is None:
        raise KeyError(f"Unknown or non-callable MCP tool: {name}")

    actor_context = dict(actor) if isinstance(actor, dict) else None
    if actor_context is not None:
        actor_id = str(actor_context.get("id") or actor_context.get("user_id") or "").strip()
        if actor_id:
            actor_context["id"] = actor_id
            actor_context["user_id"] = actor_id

    async def _invoke() -> Any:
        kwargs: Dict[str, Any] = {}
        if actor_context is not None:
            try:
                if "actor" in inspect.signature(target.handler).parameters:
                    kwargs["actor"] = actor_context
            except (TypeError, ValueError):
                pass
        result = target.handler(arguments or {}, tenant_id, **kwargs)
        return await result if inspect.isawaitable(result) else result

    if actor_context is not None:
        from ai.services import copilot_scope

        with copilot_scope.for_actor(actor_context):
            result = await _invoke()
    else:
        result = await _invoke()
    return result if isinstance(result, dict) else {"result": result}
