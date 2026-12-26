"""13-Module Unified Read-Only Zero-Token Capability Bus for Nexora Copilot."""
from __future__ import annotations
import json, logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence
from ai.security.sanitizer import sanitize_data
from ai.services import copilot_scope
from ai.services.entity_context import lookup_device_in_db
from ai.services.intent_parser import extract_asset_filters
from ai.services.local_ops_queries import query_interface_anomalies, query_ipam_prefix_usage, query_recent_config_changes, query_topology_neighbors
from core.rbac import authorize_resource
from database.core import get_db_connection
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate as rack_device_scope_predicate

logger = logging.getLogger(__name__)
_ALL_ROLES = frozenset({"administrator", "admin", "operator", "viewer", "user"})
_MODULE_ALLOWED_ROLES: Dict[str, frozenset[str]] = {
    **{m: _ALL_ROLES for m in ("overview", "device_profile", "topology_neighbors", "interface_anomalies", "racks", "ipam_prefix", "cmdb_base", "config_changes", "config_drift", "compliance", "outage_investigation", "automation_inspections", "capacity_summary")},
    "pam_sessions": frozenset({"administrator", "admin", "operator", "change requester"}),
    "credentials_meta": frozenset({"administrator", "admin", "operator"}),
    "change_orders": frozenset({"administrator", "admin", "operator", "viewer", "change requester"}),
    "platform_audit": frozenset({"administrator", "admin"}),
}
_CATEGORY_VALUES = {
    "switch": ("switch", "switches", "l2_switch", "layer2_switch", "layer_2_switch", "l3_switch", "layer3_switch", "layer_3_switch", "network_switch"),
    "router": ("router", "routers", "gateway"),
    "firewall": ("firewall", "firewalls", "security_appliance"),
}
_LEGACY_ROLES = {
    "switch": ("switch", "core", "access", "distribution", "dist", "aggregation", "l2", "l3switch"),
    "router": ("router", "gateway", "edge", "border"),
    "firewall": ("firewall", "security"),
}
_MODULE_LABELS = {"pam_sessions": "操作工作台（PAM 登录审计）", "credentials_meta": "CMDB 凭据目录", "platform_audit": "平台管理与系统审计"}
_MODULE_REQUIRED_ENTITLEMENTS: Dict[str, tuple[str, ...]] = {
    "overview": ("cmdb",),
    "device_count_summary": ("cmdb",),
    "device_profile": ("cmdb",),
    "cmdb_base": ("cmdb",),
    "credentials_meta": ("cmdb",),
    "platform_audit": ("cmdb",),
    "pam_sessions": ("pam",),
    "racks": ("dcim",),
    "ipam_prefix": ("ipam",),
    "topology_neighbors": ("topology",),
    "interface_anomalies": ("monitoring",),
    "config_changes": ("config_basic",),
    "config_drift": ("automation",),
    "compliance": ("automation",),
    "automation_inspections": ("automation",),
    "change_orders": ("enterprise",),
    "capacity_summary": ("dcim", "ipam"),
    "disambiguate": (),
}

def _license_denied_response(module: str, reason: str, policy_revision: int = 0) -> Dict[str, Any]:
    return _resp(
        module,
        f"## 授权提示\n\n当前授权未启用所需模块或授权状态不可核实（`{reason}`）；本次未读取数据，未调用外部模型（0 Token）。",
        denied=True,
        status="denied",
        error_code=reason,
        policy_revision=int(policy_revision),
        evidence=[],
        source_evidence=[],
        fact_note=f"授权未放行（{reason}），未执行查询",
    )

def _cite(doc: str, doc_id: str) -> Dict[str, str]:
    return {"document": doc, "document_id": doc_id, "trust": "system"}

def _resp(module: str, summary: str, *, matched_count: int = 0, denied: bool = False, citations: Sequence[Dict[str, Any]] = (), entity_updates: Optional[Dict[str, Any]] = None, fact_note: str = "", **extra: Any) -> Dict[str, Any]:
    return {"module": module, "matched_count": matched_count, "denied": denied, "summary": summary, "citations": list(citations), "entity_updates": entity_updates if entity_updates is not None else {}, "fact_note": fact_note, **extra}

def check_module_access(roles: Optional[Sequence[str]], module: str) -> bool:
    allowed = _MODULE_ALLOWED_ROLES.get(module)
    if not allowed: return True
    norm = {str(r or "").strip().lower() for r in (roles or []) if str(r or "").strip()}
    return True if not norm else bool(norm & allowed)

def _days_from_query(query: str, default_days: int = 7) -> int:
    q = str(query or "").lower()
    if any(m in q for m in ("今天", "今日", "24小时", "24h", "当天")): return 1
    if any(m in q for m in ("昨天", "昨日", "48小时")): return 2
    if any(m in q for m in ("30天", "一个月", "本月", "近一月")): return 30
    return default_days

def _device_scope_label(entities: Dict[str, Any], device: Optional[Dict[str, Any]] = None) -> str:
    if device:
        hn, ip = str(device.get("hostname") or "").strip(), str(device.get("ip_address") or "").strip()
        if hn and ip: return f"{hn} ({ip})"
        if hn or ip: return hn or ip
    req = str(entities.get("scope_label") or "").strip()
    if copilot_scope.is_restricted():
        return f"{copilot_scope.scope_label()}（筛选：{req}）" if req and req not in {"全网", "所有", "全部"} else copilot_scope.scope_label()
    return req or copilot_scope.scope_label()

def _scope_unsupported_response(module: str) -> Dict[str, Any]:
    return _resp(module, f"## 查询范围受限\n\n当前账号只能查看授权设备范围，模块 **{module}** 暂不支持该范围过滤；本次未执行查询。", denied=True, status="restricted")

def _unavailable_target_response(module: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    target = str(entities.get("explicit_ip") or entities.get("explicit_hostname") or entities.get("scope_label") or "目标设备")
    return _resp(module, f"## 目标设备不可用\n\n目标 **`{target}`** 在当前可见范围内没有可查询的 CMDB 记录；可能未纳管，或不在当前授权范围内。", status="empty")

def _denied_response(module: str, label: str) -> Dict[str, Any]:
    return _resp(module, f"## 权限提示\n\n当前账号缺少 **{label}** 的只读查看权限，已按安全策略拦截查询（未调用外部模型，0 Token）。如需访问，请联系管理员在「平台管理 → 用户与权限」中授权。", denied=True, status="denied")

def _scoped_query_denied(module: str, reason: str) -> Dict[str, Any]:
    scope_label = copilot_scope.scope_label() if copilot_scope.current_scope() is not None else "未知授权范围"
    return _resp(module, f"## 查询范围未知\n\n无法确认当前账号的 {scope_label} 及资源授权；本次未查询数据。", denied=True, status="denied", scope_status="unknown", scope=scope_label, source=[], observed_at=None, freshness="unknown", coverage={"complete": False, "query_performed": False}, truncated=False, error_code=reason, evidence=[], source_evidence=[], fact_note="授权范围未知，未执行查询")

def _local_query_status(result: Dict[str, Any]) -> str:
    if result.get("denied"): return "denied"
    st = str(result.get("status") or "").strip().lower()
    if st == "restricted": return "denied"
    if st in {"failed", "failure"}: return "error"
    if st == "partial_failed": st = "partial"
    fresh = str(result.get("freshness") or "").strip().lower()
    if st in {"success", "partial"} and fresh in {"stale", "expired", "historical"}: return "stale"
    if st in {"success", "partial"} and fresh not in {"fresh", "recent", "current"}: return "unknown"
    if st in {"success", "empty", "partial", "error", "timeout", "denied", "unknown", "stale"}: return st
    if result.get("error_code"): return "error"
    try:
        if int(result.get("matched_count") or 0) > 0:
            return "success" if fresh in {"fresh", "recent", "current"} else "unknown"
    except (TypeError, ValueError):
        pass
    return "unknown"

def _wrap_local_query_result(module: str, result: Dict[str, Any], *, entity_updates: Dict[str, Any], fact_note: str, default_source: str) -> Dict[str, Any]:
    st = _local_query_status(result)
    cites = [] if st in {"denied", "error", "timeout", "unknown", "stale"} else (result.get("citations") or [])
    wrapped = _resp(
        module, result.get("summary") or "本地只读查询没有返回可核实结果。", matched_count=int(result.get("matched_count") or 0),
        denied=(st == "denied"), citations=cites, entity_updates=entity_updates, fact_note=fact_note, status=st,
        scope=result.get("scope") or copilot_scope.scope_label(), source=result.get("source") or default_source,
        observed_at=result.get("observed_at"), freshness=result.get("freshness") or "unknown",
        coverage=result.get("coverage"), truncated=result.get("truncated"), error_code=result.get("error_code"),
        evidence=result.get("evidence") or [],
    )
    if result.get("scope_status") is not None: wrapped["scope_status"] = result["scope_status"]
    for k in ("data", "evidence_id", "evidence_ids", "source_evidence", "tool_results"):
        if k in result: wrapped[k] = result[k]
    return wrapped

def _query_overview(actor: Optional[Dict[str, Any]], *, status: Any = None) -> Dict[str, Any]:
    if not isinstance(actor, dict) or not copilot_scope.current_scope():
        return _scoped_query_denied("overview", "actor_or_scope_unbound")
    scope_label = copilot_scope.scope_label()
    scope_sql, scope_params = copilot_scope.device_predicate("d")
    dev_filter = f" AND ({scope_sql})" if scope_sql else ""
    total_dev = online_dev = active_alerts = critical_alerts = recent_runs = success_runs = 0
    restricted = copilot_scope.is_restricted()
    has_mon = bool(status.has_module("monitoring")) if status is not None and callable(getattr(status, "has_module", None)) else False
    has_auto = bool(status.has_module("automation")) if status is not None and callable(getattr(status, "has_module", None)) else False
    alerts_status = "empty" if has_mon else "denied"
    insp_status, now = (("unknown" if restricted else "empty") if has_auto else "denied"), datetime.now(timezone.utc).isoformat()
    try:
        with get_db_connection() as conn:
            if (row := conn.execute("SELECT COUNT(*), SUM(CASE WHEN LOWER(COALESCE(d.status, '')) IN ('online', 'up') THEN 1 ELSE 0 END) FROM devices d WHERE 1=1" + dev_filter, tuple(scope_params)).fetchone()):
                total_dev, online_dev = int(row[0] or 0), int(row[1] or 0)
            if has_mon:
                a_sql, a_params = copilot_scope.device_predicate("d")
                a_filter = f" AND ({a_sql})" if a_sql else ""
                if (arow := conn.execute("SELECT COUNT(*), SUM(CASE WHEN LOWER(COALESCE(a.severity, '')) IN ('critical', 'high', 'emergency') THEN 1 ELSE 0 END) FROM alert_events a JOIN devices d ON d.id = a.device_id WHERE COALESCE(a.resolved_at, '') = ''" + a_filter, tuple(a_params)).fetchone()):
                    active_alerts, critical_alerts = int(arow[0] or 0), int(arow[1] or 0)
                    alerts_status = "success" if active_alerts else "empty"
            if has_auto and not restricted:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
                if (irow := conn.execute("SELECT COUNT(*), SUM(CASE WHEN LOWER(COALESCE(status, '')) IN ('completed', 'success') THEN 1 ELSE 0 END) FROM inspection_runs WHERE started_at >= ?", (cutoff,)).fetchone()):
                    recent_runs, success_runs = int(irow[0] or 0), int(irow[1] or 0)
                    insp_status = "success" if recent_runs else "empty"
    except Exception as exc:
        logger.warning("Overview query failed: %s", type(exc).__name__)
        src_list = ["devices"] + (["alert_events"] if has_mon else []) + (["inspection_runs"] if has_auto else [])
        se = [{"status": "error", "source": "overview", "scope": scope_label, "evidence_ids": [], "data": [], "observed_at": now, "freshness": "unknown", "coverage": {"complete": False}, "truncated": False, "error_code": "OVERVIEW_QUERY_FAILED"}]
        return _resp("overview", f"## 网络总览\n\n{scope_label}的数据读取失败，本次没有可核实的统计结果。", status="error", scope=scope_label, source=src_list, observed_at=now, freshness="unknown", coverage={"complete": False, "query_performed": False}, truncated=False, error_code="OVERVIEW_QUERY_FAILED", evidence=[], source_evidence=se, entity_updates={"last_module": "overview"}, fact_note=f"{scope_label} overview 查询失败")
    online_pct = round((online_dev / total_dev) * 100, 1) if total_dev else 0.0
    alert_line = (
        f"- **未恢复告警**：**{active_alerts}** 条（严重/高级别 **{critical_alerts}** 条）"
        if has_mon
        else "- **未恢复告警**：未启用监控模块（未读取告警数据）"
    )
    insp_line = (
        "- **近 24 小时巡检**：未启用自动化模块（未读取巡检数据）"
        if not has_auto
        else ("- **近 24 小时巡检**：未知（巡检表只有跨范围汇总，本次未返回全局统计）" if insp_status == "unknown" else f"- **近 24 小时巡检任务**：共 **{recent_runs}** 次（成功 **{success_runs}** 次）")
    )
    lines = [
        f"## Nexora 运行总览（{scope_label}，本地只读）", "",
        f"- **CMDB 在线设备**：**{online_pct}%**（{online_dev} / {total_dev} 台）",
        alert_line,
        insp_line,
        "", "> 以上数字仅按当前授权模块与设备范围查询；它们是 PostgreSQL 中的状态记录，不等同于实时探测。",
    ]
    se = [
        {"status": "success" if total_dev else "empty", "source": "PostgreSQL devices", "scope": scope_label, "evidence_ids": [], "data": {"total_devices": total_dev, "online_devices": online_dev, "online_pct": online_pct}, "observed_at": now, "freshness": "unknown", "coverage": {"complete": True, "visible_device_count": total_dev}, "truncated": False, "error_code": None},
        {"status": alerts_status, "source": "PostgreSQL alert_events", "scope": scope_label, "evidence_ids": [], "data": {"active_alerts": active_alerts, "critical_alerts": critical_alerts} if has_mon else {}, "observed_at": now, "freshness": "unknown", "coverage": {"complete": has_mon, "device_scope_applied": has_mon}, "truncated": False, "error_code": None if has_mon else "MODULE_DISABLED:monitoring"},
        {"status": insp_status, "source": "PostgreSQL inspection_runs", "scope": scope_label, "evidence_ids": [], "data": {"recent_runs": recent_runs, "success_runs": success_runs} if insp_status in {"success", "empty"} else {}, "observed_at": now, "freshness": "unknown", "coverage": {"complete": insp_status in {"success", "empty"}, "reason": "module_disabled" if not has_auto else ("run totals are not device-scoped" if insp_status == "unknown" else None)}, "truncated": False, "error_code": None if has_auto else "MODULE_DISABLED:automation"},
    ]
    st = "partial" if (insp_status in {"unknown", "denied"} or alerts_status == "denied") else ("empty" if not (total_dev or active_alerts or recent_runs) else "success")
    cites = [_cite("Nexora devices", "devices")] + ([_cite("Nexora alert_events", "alert_events")] if has_mon else []) + ([_cite("Nexora inspection_runs", "inspection_runs")] if insp_status in {"success", "empty"} else [])
    src_list = ["devices"] + (["alert_events"] if has_mon else []) + (["inspection_runs"] if has_auto else [])
    alert_note = f"，未恢复告警 {active_alerts} 条" if has_mon else ""
    return _resp("overview", "\n".join(lines), matched_count=total_dev, citations=cites, entity_updates={"last_module": "overview"}, fact_note=f"{scope_label}: {online_dev}/{total_dev} CMDB 在线记录{alert_note}", status=st, scope=scope_label, source=src_list, observed_at=now, freshness="unknown", coverage={"visible_devices": total_dev, "alerts_complete": has_mon, "inspections_complete": insp_status in {"success", "empty"}}, truncated=False, error_code=None, evidence=[dict(i) for i in se], source_evidence=se)

def _query_device_profile(entities: Dict[str, Any], *, status: Any = None) -> Dict[str, Any]:
    device = entities.get("device")
    if device and copilot_scope.current_scope() is not None:
        did = str(device.get("id") or "").strip() if isinstance(device, dict) else ""
        device = lookup_device_in_db(device_id=did) if did else None
    if not device:
        target = entities.get("explicit_ip") or entities.get("explicit_hostname") or entities.get("scope_label") or "目标设备"
        cites = [] if copilot_scope.current_scope() is not None else [_cite("Nexora CMDB devices", "devices")]
        return _resp("device_profile", f"## 设备档案查询\n\n当前查询范围内未找到 **`{target}`** 的 CMDB 设备记录；它可能未纳管，或不在当前授权范围内。\n\n> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。", status="empty", citations=cites, entity_updates={"last_module": "device_profile"})
    has_mod = getattr(status, "has_module", None)
    can_mon = bool(has_mod("monitoring")) if callable(has_mod) else False
    can_dcim = bool(has_mod("dcim")) if callable(has_mod) else False
    can_pam = bool(has_mod("pam")) if callable(has_mod) else False
    can_cfg = bool(has_mod("config_basic")) if callable(has_mod) else False
    can_topo = bool(has_mod("topology")) if callable(has_mod) else False
    rack_info, rack_err = ("未启用机柜模块" if not can_dcim else "-"), False
    active_alerts, alert_err = 0, False
    if can_mon or can_dcim:
        try:
            with get_db_connection() as conn:
                if can_mon:
                    try:
                        if (ar := conn.execute("SELECT COUNT(*) FROM alert_events WHERE device_id = ? AND COALESCE(resolved_at, '') = ''", (device["id"],)).fetchone()):
                            active_alerts = int(ar[0] or 0)
                    except Exception:
                        alert_err = True
                if can_dcim:
                    try:
                        if (pr := conn.execute("SELECT pa.rack, pa.rack_unit FROM physical_assets pa JOIN devices d ON d.asset_id = pa.id WHERE d.id = ? LIMIT 1", (device["id"],)).fetchone()) and (pr[0] or pr[1]):
                            rack_info = f"{pr[0] or '-'} / {pr[1] or '-'}"
                    except Exception:
                        rack_err = True
        except Exception:
            if can_mon: alert_err = True
            if can_dcim: rack_err = True
    if rack_err: rack_info = "无法核实（数据读取失败）"
    alert_display = "未启用监控模块" if not can_mon else ("无法核实（数据读取失败）" if alert_err else f"**{active_alerts}** 条")
    s = sanitize_data(device)
    label = f"{s.get('hostname') or '-'} ({s.get('ip_address') or '-'})"
    suggestions = [
        text for enabled, text in (
            (can_pam, "「这台设备最近登录了几次」"),
            (can_mon, "「它有告警吗」"),
            (can_cfg, "「最近配置改过吗」"),
            (can_topo, "「上联连着谁」"),
            (can_dcim, "「它在哪个机柜」"),
        ) if enabled
    ]
    hint_line = f"> 已锁定当前对话焦点设备，可直接继续追问：{''.join(suggestions)}（全程 0 Token）。" if suggestions else "> 已锁定当前对话焦点设备，可继续查询其基础资产档案（全程 0 Token）。"
    lines = [
        f"## 设备档案：{label}", f"查询对象：`{label}` · 来源：CMDB 只读快照（0 Token）", "",
        "| 字段 | 值 |", "|---|---|",
        f"| 主机名 | `{s.get('hostname') or '-'}` |", f"| 管理 IP | `{s.get('ip_address') or '-'}` |",
        f"| 厂商 / 平台 | {s.get('vendor') or '-'} / `{s.get('platform') or '-'}` |",
        f"| 型号 / 版本 | {s.get('model') or '-'} / `{s.get('version') or '-'}` |",
        f"| 角色 / 状态 | {s.get('role') or '-'} / **{s.get('status') or '-'}** |",
        f"| 站点 / 机柜 U 位 | {s.get('site') or '-'} / {rack_info} |",
        f"| 当前未恢复告警 | {alert_display} |", "",
        hint_line,
    ]
    alert_note = "" if not can_mon else ("，未恢复告警无法核实" if alert_err else f"，未恢复告警 {active_alerts} 条")
    return _resp("device_profile", "\n".join(lines), matched_count=1, citations=[_cite("Nexora CMDB devices", "devices")], entity_updates={"active_device": device, "active_vendor": str(device.get("vendor") or "").lower() or None, "active_site": device.get("site") or None, "last_module": "device_profile"}, fact_note=f"设备 {label}，{s.get('vendor')} {s.get('model')}，状态 {s.get('status')}{alert_note}")

def _query_pam_sessions(query: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    days, device, explicit_ip, scope_label = _days_from_query(query, 7), entities.get("device"), entities.get("explicit_ip"), _device_scope_label(entities, entities.get("device"))
    if device and copilot_scope.current_scope() is not None:
        did = str(device.get("id") or "").strip() if isinstance(device, dict) else ""
        device = lookup_device_in_db(device_id=did) if did else None
        if device is None:
            return _unavailable_target_response("pam_sessions", entities)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows, total_count, active_count = [], 0, 0
    try:
        with get_db_connection() as conn:
            where, params = ["created_at >= ?"], [cutoff]
            if copilot_scope.is_restricted():
                d_sql, d_params = copilot_scope.device_predicate("d")
                where.append(f"EXISTS (SELECT 1 FROM devices d WHERE (d.id = pam_sessions.device_id OR (pam_sessions.device_id IS NULL AND d.ip_address = pam_sessions.target_ip)) AND ({d_sql}))")
                params.extend(d_params)
            if device:
                clauses = []
                for col, val in (("device_id = ?", device.get("id")), ("target_ip = ?", device.get("ip_address")), ("LOWER(COALESCE(target_hostname, '')) = ?", str(device.get("hostname") or "").lower() or None)):
                    if val: clauses.append(col); params.append(val)
                if clauses: where.append(f"({' OR '.join(clauses)})")
            elif explicit_ip:
                where.append("target_ip = ?"); params.append(explicit_ip)
            ws = " AND ".join(where)
            if (cr := conn.execute(f"SELECT COUNT(*), SUM(CASE WHEN LOWER(COALESCE(status, '')) IN ('active', 'connected', 'connecting') THEN 1 ELSE 0 END) FROM pam_sessions WHERE {ws}", tuple(params)).fetchone()):
                total_count, active_count = int(cr[0] or 0), int(cr[1] or 0)
            for r in conn.execute(f"SELECT created_at, requester_username, login_username, session_kind, target_hostname, target_ip, status, command_count, risk_level FROM pam_sessions WHERE {ws} ORDER BY created_at DESC LIMIT 15", tuple(params)).fetchall():
                rows.append({"time": str(r[0] or "-")[:19].replace("T", " "), "user": str(r[1] or "-"), "login_as": str(r[2] or "-"), "kind": str(r[3] or "ssh"), "target": str(r[4] or r[5] or "-"), "status": str(r[6] or "-"), "cmds": int(r[7] or 0), "risk": str(r[8] or "low")})
    except Exception as exc:
        logger.warning("PAM session query failed: %s", type(exc).__name__)
        return _resp("pam_sessions", "## 操作工作台（PAM）登录记录\n\n**无法核实**：本地 PAM 会话表只读查询失败，请稍后重试。", status="error", error_code="PAM_QUERY_FAILED", citations=[], entity_updates={"last_module": "pam_sessions"}, fact_note="PAM 登录记录查询失败，无法核实")
    safe_rows = sanitize_data(rows)
    lines = ["## 操作工作台（PAM）登录审计（本地只读）", "", f"查询范围：**{scope_label}** · 最近 **{days}** 天共登录 **{total_count}** 次（当前活跃会话 **{active_count}** 个）。"]
    if safe_rows:
        lines.extend(["", "| 时间 | 平台用户 | 登录账号 | 方式 | 目标设备 | 状态 | 命令数 | 风险 |", "|---|---|---|---|---|---|---:|---|", *(f"| {i['time']} | {i['user']} | {i['login_as']} | {i['kind']} | {i['target']} | {i['status']} | {i['cmds']} | {i['risk']} |" for i in safe_rows)])
    else:
        lines.append("\n该时间范围内无登录记录。")
    lines.append("\n> 数据来源：PostgreSQL `pam_sessions` 只读快照（0 Token）。")
    updates: Dict[str, Any] = {"last_module": "pam_sessions", **({"active_device": device} if device else {})}
    return _resp("pam_sessions", "\n".join(lines), matched_count=total_count, status="success" if total_count else "empty", citations=[_cite("Nexora PAM sessions", "pam_sessions")], entity_updates=updates, fact_note=f"{scope_label} 最近 {days} 天 PAM 登录 {total_count} 次（活跃 {active_count}）")

def _query_racks(entities: Dict[str, Any]) -> Dict[str, Any]:
    device, site, rows = entities.get("device"), entities.get("site"), []
    bound = copilot_scope.current_scope()
    if device and bound is not None:
        did = str(device.get("id") or "").strip() if isinstance(device, dict) else ""
        device = lookup_device_in_db(device_id=did) if did else None
        if device is None:
            return _unavailable_target_response("racks", entities)
    if not device and bound is not None and copilot_scope.is_restricted():
        if bound.site_ids is not None and not bound.site_ids:
            if bound.device_group_ids:
                return _scope_unsupported_response("racks")
            return _scoped_query_denied("racks", "rack_site_scope_empty")
        if bound.site_ids is None and bound.device_group_ids:
            return _scope_unsupported_response("racks")
    try:
        with get_db_connection() as conn:
            if device:
                pr = conn.execute("SELECT hostname, site_id, rack, rack_unit, vendor, model FROM physical_assets WHERE LOWER(COALESCE(hostname, '')) = ? LIMIT 1", (str(device.get("hostname") or "").lower(),)).fetchone()
                if pr and (pr[2] or pr[3]):
                    summary = f"## 机柜与 U 位信息\n\n查询对象：**{entities['scope_label']}**\n\n- 所在机柜：**{pr[2] or '未登记'}**\n- U 位：**{pr[3] or '未登记'}**\n- 站点：`{pr[1] or device.get('site') or '-'}`\n\n> 数据来源：PostgreSQL `physical_assets` 只读快照（0 Token）。"
                else:
                    summary = f"## 机柜与 U 位信息\n\n查询对象：**{entities['scope_label']}** — 资产表中暂未登记该设备的机柜/U 位信息。\n\n> 数据来源：PostgreSQL `physical_assets` 只读快照（0 Token）。"
                return _resp("racks", summary, matched_count=1 if (pr and pr[2]) else 0, status="success" if (pr and pr[2]) else "empty", citations=[_cite("Nexora physical_assets", "physical_assets")], entity_updates={"active_device": device, "last_module": "racks"}, fact_note=f"{entities['scope_label']} 机柜={pr[2] if pr else '未登记'}")
            clauses, params = [], []
            if bound is not None and bound.site_ids is not None:
                clauses.append(f"site_id IN ({','.join('?' for _ in bound.site_ids)})")
                params.extend(bound.site_ids)
            if site:
                clauses.append("(LOWER(COALESCE(datacenter, '')) LIKE ? OR LOWER(COALESCE(rack_code, '')) LIKE ?)")
                params.extend([f"%{site.lower()}%", f"%{site.lower()}%"])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            for r in conn.execute(f"SELECT rack_code, rack_name, datacenter, room, total_u, used_u, available_u FROM racks {where} ORDER BY available_u ASC LIMIT 20", tuple(params)).fetchall():
                tu, uu = int(r[4] or 42), int(r[5] or 0)
                au = int(r[6] if r[6] is not None else max(0, tu - uu))
                rows.append({"code": str(r[0] or "-"), "name": str(r[1] or "-"), "dc": str(r[2] or r[3] or "-"), "total_u": tu, "used_u": uu, "avail_u": au, "pct": round((uu / tu) * 100, 1) if tu else 0.0})
    except Exception as exc:
        logger.warning("Rack query failed: %s", type(exc).__name__)
        return _resp("racks", f"## 机柜与 U 位统计（本地只读）\n\n**无法核实**：查询范围 **{entities['scope_label']}** 的机柜数据读取失败，本次没有可用结论。", status="error", error_code="RACK_QUERY_FAILED", citations=[], entity_updates={"last_module": "racks"}, fact_note="机柜查询失败，无法核实")
    if not rows:
        return _resp("racks", f"## 机柜与 U 位统计（本地只读）\n\n查询范围：**{entities['scope_label']}** — 暂未查到机柜记录（0 Token）。", status="empty", citations=[_cite("Nexora racks", "racks")], entity_updates={"last_module": "racks"}, fact_note="机柜 0 条")
    total_avail = sum(r["avail_u"] for r in rows)
    lines = ["## 机柜与 U 位容量（本地只读）", f"查询范围：**{entities['scope_label']}** · 共 **{len(rows)}** 个机柜，合计剩余可用 **{total_avail} U**。", "", "| 机柜编号 | 名称 | 机房 | 总 U | 已用 U | 剩余 U | 占用率 |", "|---|---|---|---:|---:|---:|---:|", *(f"| `{r['code']}` | {r['name']} | {r['dc']} | {r['total_u']} | {r['used_u']} | {r['avail_u']} | {r['pct']}% |" for r in rows), "\n> 数据来源：PostgreSQL `racks` 只读快照（0 Token）。"]
    return _resp("racks", "\n".join(lines), matched_count=len(rows), status="success", citations=[_cite("Nexora racks", "racks")], entity_updates={"last_module": "racks"}, fact_note=f"共 {len(rows)} 个机柜，剩余 {total_avail}U")

def _query_config_drift_or_compliance(kind: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    ok, live_rev, _status, reason = copilot_scope.check_ai_entitlement("automation")
    if not ok:
        return _license_denied_response(kind, reason, live_rev)
    device = entities.get("device") if isinstance(entities.get("device"), dict) else None
    title = "配置漂移检查" if kind == "config_drift" else "配置合规基线检查"
    sources = ["config_drift_results"] if kind == "config_drift" else ["compliance_findings", "compliance_runs"]

    def _denied(scope: str, src: Any, code: str, summary: str, note: str) -> Dict[str, Any]:
        return _resp(kind, summary, denied=True, status="denied", drift_status="unknown", scope_status="unknown", scope=scope, source=src, observed_at=None, freshness="unknown", coverage={"expected": 0, "checked": 0}, truncated=False, error_code=code, evidence=[], source_evidence=[], fact_note=note)

    if copilot_scope.current_scope() is None:
        return _denied("unknown", "unbound_scope", "scope_unbound", "## 配置状态查询\n\n无法确认当前授权设备范围，未执行查询。", "授权范围未绑定，无法查询")
    scope_label, explicit_did = _device_scope_label(entities, device), str((device or {}).get("id") or "").strip()
    if entities.get("scope_mode") in {"ambiguous", "unavailable"} or (entities.get("scope_mode") in {"explicit", "inherited"} and not explicit_did):
        return _denied(scope_label, sources, "target_unavailable", f"## 配置状态查询\n\n无法在{scope_label}内确认目标设备，未查询其他设备。", "目标设备不可用或不在授权范围")
    dev_sql, dev_params = copilot_scope.device_predicate("d")
    dev_filter, tgt_filter, tgt_params = (f" AND ({dev_sql})" if dev_sql else ""), (" AND d.id = ?" if explicit_did else ""), ((explicit_did,) if explicit_did else ())
    rows, evidence, source_evidence = [], [], []
    expected_ids, covered_ids, unknown_ids = set(), set(), set()
    run_found, run_id, run_at, run_total, run_failed, err_label, findings_trunc = False, "", "", 0, 0, "", False
    try:
        with get_db_connection() as conn:
            expected_ids = {str(r[0]) for r in conn.execute(f"SELECT d.id FROM devices d WHERE 1=1{dev_filter}{tgt_filter}", (*dev_params, *tgt_params)).fetchall() if r and r[0]}
            if explicit_did and explicit_did not in expected_ids:
                return _denied(scope_label, sources, "target_out_of_scope", f"## {title}\n\n目标设备不存在或不在{scope_label}内，未查询其他设备。", "目标设备不存在或不在授权范围")
            if kind == "config_drift":
                ranked = conn.execute(f"WITH ranked AS (SELECT r.id, r.device_id, d.hostname, r.drift_status, r.added_lines, r.removed_lines, r.changed_lines, r.checked_at, ROW_NUMBER() OVER (PARTITION BY r.device_id ORDER BY r.checked_at DESC, r.id DESC) AS position FROM config_drift_results r JOIN devices d ON d.id = r.device_id WHERE 1=1{dev_filter}{tgt_filter}) SELECT id, device_id, hostname, drift_status, added_lines, removed_lines, changed_lines, checked_at FROM ranked WHERE position = 1", (*dev_params, *tgt_params)).fetchall()
                for r in ranked:
                    eid, did, st, obs = str(r[0] or ""), str(r[1] or ""), str(r[3] or "unknown").strip().lower(), str(r[7] or "") or None
                    covered_ids.add(did)
                    item = {"hostname": str(r[2] or "-"), "status": st, "diff": f"+{int(r[4] or 0)} / -{int(r[5] or 0)} / ~{int(r[6] or 0)}", "checked_at": str(obs or "-")[:19].replace("T", " ")}
                    if st in {"drifted", "error", "unknown"}: rows.append(item)
                    if st not in {"drifted", "compliant", "in_sync", "clean", "none"}: unknown_ids.add(did)
                    evidence.append({"evidence_id": eid, "scope": scope_label, "source": "config_drift_results", "observed_at": obs, "freshness": "unknown", "data": {"device_id": did, "hostname": item["hostname"], "drift_status": st}})
                source_evidence.append({"status": "partial" if evidence else "empty", "source": "config_drift_results", "scope": scope_label, "evidence_id": evidence[0]["evidence_id"] if evidence else None, "evidence_ids": [i["evidence_id"] for i in evidence], "data": evidence, "observed_at": max((i["observed_at"] for i in evidence if i["observed_at"]), default=None), "freshness": "unknown", "coverage": {"expected": len(expected_ids), "checked": len(covered_ids)}, "truncated": False, "error_code": None})
            else:
                raw_f = conn.execute(f"SELECT f.id, COALESCE(d.hostname, f.device_id), f.device_id, f.severity, f.category, f.title, f.status, f.last_seen_at FROM compliance_findings f JOIN devices d ON d.id = f.device_id WHERE LOWER(COALESCE(f.status, 'open')) <> 'resolved' {dev_filter}{tgt_filter} ORDER BY CASE LOWER(COALESCE(f.severity, '')) WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, f.last_seen_at DESC LIMIT 101", (*dev_params, *tgt_params)).fetchall()
                findings_trunc = len(raw_f) > 100
                for r in raw_f[:100]:
                    item = {"hostname": str(r[1] or r[2] or "-"), "device_id": str(r[2] or ""), "severity": str(r[3] or "-"), "category": str(r[4] or "-"), "title": str(r[5] or "-")[:60], "status": str(r[6] or "open")}
                    rows.append(item)
                    evidence.append({"evidence_id": str(r[0] or ""), "scope": scope_label, "source": "compliance_findings", "observed_at": str(r[7] or "") or None, "freshness": "unknown", "data": item})
                runs = []
                if expected_ids:
                    rf = "AND COALESCE(scope_json::jsonb, '[]'::jsonb) @> ?::jsonb" if copilot_scope.is_restricted() else "AND (COALESCE(scope_json::jsonb, '[]'::jsonb) = '[]'::jsonb OR COALESCE(scope_json::jsonb, '[]'::jsonb) @> ?::jsonb)"
                    runs = conn.execute(f"SELECT id, scope_json, summary_json, completed_at FROM compliance_runs WHERE LOWER(COALESCE(status, '')) = 'completed' {rf} ORDER BY completed_at DESC NULLS LAST, started_at DESC LIMIT 100", (json.dumps(sorted(expected_ids)),)).fetchall()
                for run in runs:
                    try:
                        r_scope, r_sum = json.loads(run[1] or "[]"), json.loads(run[2] or "{}")
                        if not isinstance(r_scope, list) or not isinstance(r_sum, dict): continue
                        t_dev, t_chk, f_chk = int(r_sum.get("total_devices") or 0), int(r_sum.get("total_checks") or 0), int(r_sum.get("failed_checks") or 0)
                    except (TypeError, ValueError): continue
                    r_dids = {str(v) for v in r_scope if v}
                    g_run = not r_scope and not copilot_scope.is_restricted()
                    covers = (r_dids == expected_ids) if (copilot_scope.is_restricted() and not g_run) else (expected_ids.issubset(r_dids) or g_run)
                    if covers and t_dev >= len(expected_ids):
                        run_found, run_id, run_at, run_total, run_failed, covered_ids = True, str(run[0] or ""), str(run[3] or "") or None, t_chk, f_chk, set(expected_ids)
                        if run_id:
                            evidence.append({"evidence_id": run_id, "scope": scope_label, "source": "compliance_runs", "observed_at": run_at, "freshness": "unknown", "data": {"total_devices": t_dev, "total_checks": t_chk, "failed_checks": f_chk}})
                        break
                f_ev, r_ev = [i for i in evidence if i["source"] == "compliance_findings"], [i for i in evidence if i["source"] == "compliance_runs"]
                source_evidence.extend([
                    {"status": "partial" if f_ev else "empty", "source": "compliance_findings", "scope": scope_label, "evidence_id": f_ev[0]["evidence_id"] if f_ev else None, "evidence_ids": [i["evidence_id"] for i in f_ev], "data": f_ev, "observed_at": max((i["observed_at"] for i in f_ev if i["observed_at"]), default=None), "freshness": "unknown", "coverage": {"expected": len(expected_ids), "checked": None}, "truncated": findings_trunc, "error_code": None},
                    {"status": "partial" if r_ev else "empty", "source": "compliance_runs", "scope": scope_label, "evidence_id": r_ev[0]["evidence_id"] if r_ev else None, "evidence_ids": [i["evidence_id"] for i in r_ev], "data": r_ev, "observed_at": run_at, "freshness": "unknown", "coverage": {"expected": len(expected_ids), "checked": len(covered_ids)}, "truncated": False, "error_code": None},
                ])
    except Exception as exc:
        logger.warning("Config %s query failed: %s", kind, type(exc).__name__)
        err_label = type(exc).__name__
    cov = {"expected": len(expected_ids), "checked": len(covered_ids)}
    if err_label:
        return _resp(kind, f"## {title}（本地只读）\n\n**无法核实**：{scope_label}的数据读取失败（{err_label}），本次没有可用结论。", status="error", drift_status="unknown", scope=scope_label, source=sources, observed_at=None, freshness="unknown", coverage=cov, truncated=False, error_code="query_failed", evidence=[], source_evidence=[{"status": "error", "source": sources, "scope": scope_label, "evidence_id": None, "data": [], "observed_at": None, "freshness": "unknown", "coverage": cov, "truncated": False, "error_code": "query_failed"}], entity_updates={"last_module": kind}, fact_note=f"{scope_label} {kind} 查询失败，无法核实")
    safe_rows, cites = sanitize_data(rows), []
    obs_at = max((str(i["observed_at"]) for i in evidence if i.get("observed_at")), default=None)
    drift_status = "unknown"
    if kind == "config_drift":
        miss = expected_ids - covered_ids
        h_drift = sum(1 for i in evidence if i.get("data", {}).get("drift_status") == "drifted")
        h_clean = sum(1 for i in evidence if i.get("data", {}).get("drift_status") in {"compliant", "in_sync", "clean", "none"})
        if evidence: cites.append(_cite("Nexora config_drift_results", "config_drift_results"))
        verdict = f"**当前状态未知，扫描覆盖不完整**：{scope_label}有 {len(miss) + len(unknown_ids)} 台设备没有可确认的最近扫描状态。" if (miss or unknown_ids) else (f"**当前状态未知**：最近扫描记录覆盖 {len(covered_ids)}/{len(expected_ids)} 台设备；系统没有配置可用的扫描时效阈值，不能把历史结果当作当前结论。" if expected_ids else f"{scope_label}内没有可检查设备，未形成漂移结论。")
        lines = [f"## {title}（本地只读）", "", verdict]
        if obs_at: lines.append(f"最近观测时间：**{obs_at[:19].replace('T', ' ')}**；时效判定：未知（未配置阈值）。")
        if h_drift: lines.append(f"最近扫描记录中有 **{h_drift}** 台设备标记为漂移；这不是当前状态确认。")
        elif h_clean: lines.append(f"最近扫描记录未发现漂移，覆盖 **{h_clean}** 台设备；这不是当前状态确认。")
        if safe_rows:
            lines.extend(["", "| 设备 | 最近扫描记录 | 行变更 | 检查时间 |", "|---|---|---|---|", *(f"| {r['hostname']} | {r['status']} | `{r['diff']}` | {r['checked_at']} |" for r in safe_rows[:20])])
            if len(safe_rows) > 20: lines.append(f"\n仅显示 20 条，异常扫描记录共 {len(safe_rows)} 条。")
        if miss: lines.append(f"\n有 {len(miss)} 台授权范围内设备没有扫描记录。")
        lines.append("\n> 数据来源：PostgreSQL `config_drift_results` 最近一次设备扫描（0 Token）。")
        source_evidence[0]["status"] = "partial" if evidence else "empty"
    else:
        fc = len(safe_rows)
        if any(i["source"] == "compliance_findings" for i in evidence): cites.append(_cite("Nexora compliance_findings", "compliance_findings"))
        if any(i["source"] == "compliance_runs" for i in evidence): cites.append(_cite("Nexora compliance_runs", "compliance_runs"))
        if fc:
            drift_status, verdict = "drifted", f"**存在未关闭问题记录**：{scope_label}当前数据中有 {fc} 条 open、accepted 等非 resolved 状态记录。"
        elif not run_found:
            verdict = f"**无法确认合规状态**：{scope_label}没有覆盖当前设备范围的已完成评估记录。"
        elif run_failed:
            verdict = f"**无法确认合规通过**：覆盖当前范围的完成评估记录显示 {run_failed}/{run_total} 项检查未通过。"
        else:
            verdict = f"**当前合规状态未知**：最近完成评估时间为 {run_at or '未记录'}，但系统没有配置可用的合规评估时效阈值，不能据此宣称当前合规通过。"
        lines = [f"## {title}（本地只读）", "", verdict]
        if fc:
            lines.extend(["", "| 设备 | 级别 | 类别 | 问题 | 状态 |", "|---|---|---|---|---|", *(f"| {r['hostname']} | {r['severity']} | {r['category']} | {r['title']} | {r['status']} |" for r in safe_rows[:20])])
            if fc > 20: lines.append(f"\n仅显示 20 条，当前授权范围未关闭项至少 {fc} 条。")
        if findings_trunc: lines.append("\n合规问题列表超过 100 条，当前结果已截断；覆盖范围不完整。")
        if run_at: lines.append(f"\n完成评估时间：{run_at[:19].replace('T', ' ')}；时效判定：未知（未配置阈值）。")
        lines.append("\n> 数据来源：PostgreSQL `compliance_runs` 完成记录及 `compliance_findings`（0 Token）。")
    updates: Dict[str, Any] = {"last_module": kind, **({"active_device": device} if device else {})}
    return _resp(kind, "\n".join(lines), matched_count=len(evidence), citations=cites, entity_updates=updates, fact_note=f"{scope_label} {kind} 状态={drift_status}，核对 {len(covered_ids)}/{len(expected_ids)} 台设备", status="unknown" if evidence else "empty", drift_status=drift_status, coverage=cov, scope=scope_label, source=sources, observed_at=obs_at, freshness="unknown", truncated=findings_trunc, error_code=None, evidence=evidence, source_evidence=source_evidence)

def _query_automation_inspections(query: str) -> Dict[str, Any]:
    days, runs, enabled_jobs = _days_from_query(query, 7), [], 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    try:
        with get_db_connection() as conn:
            for r in conn.execute("SELECT started_at, trigger_type, status, total_devices, success_count, failed_count, warning_count FROM inspection_runs WHERE started_at >= ? ORDER BY started_at DESC LIMIT 10", (cutoff,)).fetchall():
                runs.append({"time": str(r[0] or "-")[:19].replace("T", " "), "trigger": str(r[1] or "-"), "status": str(r[2] or "-"), "total": int(r[3] or 0), "ok": int(r[4] or 0), "fail": int(r[5] or 0), "warn": int(r[6] or 0)})
            if (jr := conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE enabled = 1").fetchone()):
                enabled_jobs = int(jr[0] or 0)
    except Exception as exc:
        logger.warning("Automation inspection query failed: %s", type(exc).__name__)
        return _resp("automation_inspections", "## 自动化巡检与任务摘要（本地只读）\n\n**无法核实**：本地巡检与定时任务数据读取失败，请稍后重试。", status="error", error_code="AUTOMATION_QUERY_FAILED", citations=[], entity_updates={"last_module": "automation_inspections"}, fact_note="自动化巡检查询失败，无法核实")
    lines = ["## 自动化巡检与任务摘要（本地只读）", f"最近 **{days}** 天共执行巡检 **{len(runs)}** 次；当前已启用定时任务 **{enabled_jobs}** 个。"]
    if runs:
        lines.extend(["", "| 开始时间 | 触发方式 | 状态 | 设备数 | 成功 | 失败 | 告警 |", "|---|---|---|---:|---:|---:|---:|", *(f"| {r['time']} | {r['trigger']} | {r['status']} | {r['total']} | {r['ok']} | {r['fail']} | {r['warn']} |" for r in runs)])
    else:
        lines.append("\n该时间窗口内暂无巡检执行记录。")
    lines.append("\n> 数据来源：PostgreSQL `inspection_runs` / `scheduled_jobs` 只读快照（0 Token）。")
    return _resp("automation_inspections", "\n".join(lines), matched_count=len(runs), status="success" if runs else "empty", citations=[_cite("Nexora inspection_runs", "inspection_runs")], entity_updates={"last_module": "automation_inspections"}, fact_note=f"近 {days} 天巡检 {len(runs)} 次，启用定时任务 {enabled_jobs} 个")

def _change_order_scope_denied(reason: str, scope_label: Optional[str] = None) -> Dict[str, Any]:
    sl = scope_label or (copilot_scope.scope_label() if copilot_scope.current_scope() is not None else "未知授权范围")
    return _resp("change_orders", "## 变更工单查询\n\n无法确认当前授权设备与工单资源范围，未查询工单。", denied=True, status="denied", scope_status="unknown", scope=sl, source="change_orders", observed_at=None, freshness="unknown", coverage={"returned_count": 0, "complete": False, "query_performed": False}, truncated=False, error_code=reason, evidence=[], source_evidence=[], fact_note="变更工单查询因授权范围未知而拒绝")

def _change_order_scope_error(scope_label: str, exc: Exception) -> Dict[str, Any]:
    obs, cov = datetime.now(timezone.utc).isoformat(), {"returned_count": 0, "limit": 15, "complete": False, "query_performed": False}
    meta = {"status": "error", "source": "PostgreSQL change_orders", "scope": scope_label, "evidence_ids": [], "data": [], "observed_at": obs, "freshness": "unknown", "coverage": cov, "truncated": False, "error_code": "CHANGE_ORDER_QUERY_FAILED"}
    logger.warning("Change orders query failed: %s", type(exc).__name__)
    return _resp("change_orders", f"## 变更工单查询（本地只读）\n\n查询范围：**{scope_label}**。本地工单数据读取失败，不能据此认定没有匹配工单。", status="error", scope=scope_label, source="change_orders", observed_at=obs, freshness="unknown", coverage=cov, truncated=False, error_code="CHANGE_ORDER_QUERY_FAILED", evidence=[meta], source_evidence=[meta], entity_updates={"last_module": "change_orders"}, fact_note=f"{scope_label} 变更工单查询失败，无法核实")

def _authorized_change_order_devices(conn, actor: Dict[str, Any]) -> tuple[list[Dict[str, Any]], Any]:
    if copilot_scope.current_scope() is None: return [], None
    a_sql, a_params = copilot_scope.device_predicate("d")
    res_scope = allowed_resource_scope(conn, actor, "change_order", "view")
    r_sql, r_params = rack_device_scope_predicate(res_scope, device_alias="d")
    clauses, params = [p for p in (a_sql, r_sql) if p], [*a_params, *r_params]
    if res_scope.tenant_id:
        clauses.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?"); params.append(res_scope.tenant_id)
    ws = " AND ".join(f"({p})" for p in clauses) if clauses else "1=1"
    rows = conn.execute(f"SELECT d.id, COALESCE(d.hostname, ''), COALESCE(d.ip_address, ''), COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default'), COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')), COALESCE(d.device_group_id, '') FROM devices d WHERE {ws} ORDER BY d.id", tuple(params)).fetchall()
    allowed, cache = [], {}
    for r in rows:
        item = {"id": str(r[0] or ""), "hostname": str(r[1] or ""), "ip_address": str(r[2] or ""), "tenant_id": str(r[3] or "tenant-default"), "site_id": str(r[4] or ""), "device_group_id": str(r[5] or "")}
        key = (item["tenant_id"], item["site_id"], item["device_group_id"])
        if key not in cache:
            cache[key] = authorize_resource(actor, "change_order", "view", tenant_id=key[0], site_id=key[1], device_group_id=key[2])
        if cache[key]: allowed.append(item)
    return allowed, res_scope

def _query_change_orders(query: str, entities: Dict[str, Any], actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(actor, dict) or not (actor.get("id") or actor.get("user_id")) or not actor.get("role"):
        return _change_order_scope_denied("actor_unavailable")
    if copilot_scope.current_scope() is None:
        return _change_order_scope_denied("asset_scope_unbound")
    device = entities.get("device") if isinstance(entities.get("device"), dict) else None
    scope_label = _device_scope_label(entities, device)
    only_pending, now = any(m in str(query or "").lower() for m in ("待审批", "待审核", "审批中", "pending")), datetime.now(timezone.utc).isoformat()
    try:
        with get_db_connection() as conn:
            auth_devs, res_scope = _authorized_change_order_devices(conn, actor)
            a_ids = sorted({i["id"] for i in auth_devs if i["id"]})
            a_ips = sorted({i["ip_address"] for i in auth_devs if i["ip_address"]})
            a_hns = sorted({i["hostname"].casefold() for i in auth_devs if i["hostname"]})
            actor_tenant = str(actor.get("tenant_id") or res_scope.tenant_id or "").strip()
            a_scope = copilot_scope.current_scope()
            allow_targetless = bool(a_scope and a_scope.site_ids is None and a_scope.device_group_ids is None and res_scope.site_ids is None and res_scope.device_group_ids is None and authorize_resource(actor, "change_order", "view", tenant_id=actor_tenant or None))
            if not auth_devs and not allow_targetless:
                return _change_order_scope_denied("change_order_scope_denied", scope_label)
            tid = str(device.get("id") or "").strip() if device else ""
            if tid and tid not in set(a_ids):
                return _change_order_scope_denied("target_out_of_scope", scope_label)
            jv = "COALESCE(NULLIF(co.target_devices_json, '')::jsonb, '[]'::jsonb)"
            ja = f"CASE WHEN jsonb_typeof({jv}) = 'array' THEN {jv} ELSE '[]'::jsonb END"
            t_id, t_ip, t_hn = "COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', ''))", "COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', ''))", "NULLIF(LOWER(COALESCE(t.value->>'hostname', '')), '')"
            t_match = f"({t_id} = ANY(?::text[]) OR {t_ip} = ANY(?::text[]) OR {t_hn} = ANY(?::text[]))"
            t_invalid = f"(({t_id} IS NOT NULL AND {t_id} <> ALL(?::text[])) OR ({t_ip} IS NOT NULL AND {t_ip} <> ALL(?::text[])) OR ({t_hn} IS NOT NULL AND LOWER(COALESCE(t.value->>'hostname', '')) <> ALL(?::text[])) OR ({t_id} IS NULL AND {t_ip} IS NULL AND NULLIF(t.value->>'hostname', '') IS NULL))"
            where, params = [], []
            if actor_tenant: where.append("co.tenant_id = ?"); params.append(actor_tenant)
            if only_pending: where.append("LOWER(COALESCE(co.status, '')) IN ('pending', 'pending_approval', 'submitted')")
            targeted = f"(jsonb_typeof({jv}) = 'array' AND jsonb_array_length({ja}) > 0 AND EXISTS (SELECT 1 FROM jsonb_array_elements({ja}) AS t(value) WHERE {t_match}) AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements({ja}) AS t(value) WHERE {t_invalid}))"
            where.append(f"({targeted} OR (jsonb_typeof({jv}) = 'array' AND jsonb_array_length({ja}) = 0))" if allow_targetless else targeted)
            params.extend((a_ids, a_ips, a_hns, a_ids, a_ips, a_hns))
            if tid:
                where.append(f"EXISTS (SELECT 1 FROM jsonb_array_elements({ja}) AS t(value) WHERE {t_id} = ? OR {t_ip} = ? OR LOWER(COALESCE(t.value->>'hostname', '')) = ?)")
                params.extend((tid, str(device.get("ip_address") or "").strip(), str(device.get("hostname") or "").casefold()))
            raw = conn.execute(f"SELECT co.id, co.order_number, co.title, co.order_type, co.priority, co.status, co.requester_username, co.approver_username, co.updated_at, co.target_devices_json FROM change_orders co WHERE {' AND '.join(where)} ORDER BY co.id DESC LIMIT 101", tuple(params)).fetchall()
    except Exception as exc:
        return _change_order_scope_error(scope_label, exc)
    trunc, rows = len(raw) > 100, []
    for item in raw[:100]:
        try: targets = json.loads(item[9] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError): continue
        if isinstance(targets, list) and targets:
            rows.append({"id": str(item[0] or ""), "no": str(item[1] or "-"), "title": str(item[2] or "-")[:50], "type": str(item[3] or "-"), "priority": str(item[4] or "-"), "status": str(item[5] or "-"), "requester": str(item[6] or "-"), "approver": str(item[7] or "-"), "updated_at": str(item[8] or "")})
    safe_rows = sanitize_data(rows)
    st = "partial" if trunc else ("success" if safe_rows else "empty")
    cov = {"returned_count": len(safe_rows), "limit": 100, "complete": not trunc, "scope_filter": "all target devices must be in the intersection of asset:view and change_order:view"}
    ev = [{"status": st, "source": "PostgreSQL change_orders", "scope": scope_label, "evidence_ids": [r["id"] for r in safe_rows if r.get("id")], "data": safe_rows, "observed_at": now, "freshness": "unknown", "coverage": cov, "truncated": trunc, "error_code": None}]
    lines = ["## 变更工单查询（本地只读）", f"查询范围：**{scope_label}** · 共查到 **{len(safe_rows)}** 条{'待审批' if only_pending else ''}变更工单。"]
    if safe_rows:
        lines.extend(["", "| 工单号 | 标题 | 类型 | 优先级 | 状态 | 申请人 | 审批人 | 最近更新时间 |", "|---|---|---|---|---|---|---|---|", *(f"| `{r['no']}` | {r['title']} | {r['type']} | {r['priority']} | {r['status']} | {r['requester']} | {r['approver']} | {r['updated_at'] or '未知'} |" for r in safe_rows)])
    if trunc: lines.append("\n结果已截断：超过 100 条，当前只显示最近 100 条。")
    lines.append("\n> 数据来源：PostgreSQL `change_orders`；只返回全部目标均处于已授权设备范围的工单。")
    cites = [_cite("Nexora change_orders", "change_orders")] if safe_rows else []
    updates: Dict[str, Any] = {"last_module": "change_orders", **({"active_device": device} if device else {})}
    return _resp("change_orders", "\n".join(lines), matched_count=len(safe_rows), citations=cites, entity_updates=updates, fact_note=f"{scope_label} 关联变更工单 {len(safe_rows)} 条", status=st, scope=scope_label, source="change_orders", observed_at=now, freshness="unknown", coverage=cov, truncated=trunc, error_code=None, evidence=ev, source_evidence=ev)

def _query_cmdb_base(query: str) -> Dict[str, Any]:
    q = str(query or "").lower()
    if "凭据" in q or "credential" in q:
        rows = []
        try:
            with get_db_connection() as conn:
                rows = [(str(r[0] or "-"), str(r[1] or "-"), str(r[2] or "-"), str(r[3] or "-")[:19]) for r in conn.execute("SELECT credential_name, credential_type, account_role, created_at FROM credentials ORDER BY created_at DESC LIMIT 20").fetchall()]
        except Exception as exc:
            logger.warning("CMDB credentials metadata query failed: %s", type(exc).__name__)
            return _resp("credentials_meta", "## CMDB 凭据目录概览（脱敏只读）\n\n**无法核实**：本地凭据目录读取失败，请稍后重试。", status="error", error_code="CMDB_QUERY_FAILED", citations=[], entity_updates={"last_module": "cmdb_base"}, fact_note="CMDB 凭据目录查询失败，无法核实")
        lines = ["## CMDB 凭据目录概览（脱敏只读）", f"共登记 **{len(rows)}** 组凭据（仅展示名称与角色元数据，密码/私钥/Community 物理级隔离不读取）。"]
        if rows: lines.extend(["", "| 凭据名称 | 类型 | 角色 | 创建时间 |", "|---|---|---|---|", *(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} |" for r in rows)])
        lines.append("\n> 数据来源：PostgreSQL `credentials` 元数据（0 Token）。")
        return _resp("credentials_meta", "\n".join(lines), matched_count=len(rows), status="success" if rows else "empty", citations=[_cite("Nexora credentials metadata", "credentials")], entity_updates={"last_module": "cmdb_base"}, fact_note=f"CMDB 凭据共 {len(rows)} 组")
    sites = []
    try:
        with get_db_connection() as conn:
            sites = [(str(r[0] or "-"), str(r[1] or "-"), str(r[2] or "-"), str(r[3] or "active")) for r in conn.execute("SELECT site_code, site_name, city, status FROM sites ORDER BY site_code LIMIT 30").fetchall()]
    except Exception as exc:
        logger.warning("CMDB sites query failed: %s", type(exc).__name__)
        return _resp("cmdb_base", "## CMDB 站点目录（本地只读）\n\n**无法核实**：本地站点目录读取失败，请稍后重试。", status="error", error_code="CMDB_QUERY_FAILED", citations=[], entity_updates={"last_module": "cmdb_base"}, fact_note="CMDB 站点查询失败，无法核实")
    lines = ["## CMDB 站点目录（本地只读）", f"当前共登记 **{len(sites)}** 个站点。"]
    if sites: lines.extend(["", "| 站点编号 | 站点名称 | 城市 | 状态 |", "|---|---|---|---|", *(f"| `{s[0]}` | {s[1]} | {s[2]} | {s[3]} |" for s in sites)])
    lines.append("\n> 数据来源：PostgreSQL `sites` 只读快照（0 Token）。")
    return _resp("cmdb_base", "\n".join(lines), matched_count=len(sites), status="success" if sites else "empty", citations=[_cite("Nexora sites", "sites")], entity_updates={"last_module": "cmdb_base"}, fact_note=f"CMDB 站点共 {len(sites)} 个")

def _query_platform_audit() -> Dict[str, Any]:
    cnt = 0
    try:
        with get_db_connection() as conn:
            if (r := conn.execute("SELECT COUNT(*) FROM users").fetchone()): cnt = int(r[0] or 0)
    except Exception as exc:
        logger.warning("Platform audit query failed: %s", type(exc).__name__)
        return _resp("platform_audit", "## 平台管理概览（本地只读）\n\n**无法核实**：平台账号统计读取失败，请稍后重试。", status="error", error_code="PLATFORM_AUDIT_QUERY_FAILED", citations=[], entity_updates={"last_module": "platform_audit"}, fact_note="平台账号统计查询失败，无法核实")
    return _resp("platform_audit", f"## 平台管理概览（本地只读）\n\n- 当前系统登记账号总数：**{cnt}** 个。\n- 详细权限变更与系统操作审计请在左侧「平台管理 → 审计日志」中按时间范围检索。\n\n> 数据来源：PostgreSQL `users` 只读快照（0 Token）。", matched_count=cnt, status="success" if cnt else "empty", citations=[_cite("Nexora platform users", "users")], entity_updates={"last_module": "platform_audit"}, fact_note=f"平台账号 {cnt} 个")

def _query_device_count_summary(query: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    vendor = str(entities.get("vendor") or "").strip().lower() or None
    role = str(entities.get("role") or "").strip().lower() or None
    status = None if any(m in str(query or "") for m in ("都在线", "全在线", "在线吗", "离线了吗")) else (str(entities.get("status") or "").strip().lower() or None)
    category = str(entities.get("device_category") or extract_asset_filters(query).get("device_category") or "").strip().lower() or None
    site = str(entities.get("site") or "").strip() or None
    where, params = ["1=1"], []
    s_sql, s_params = copilot_scope.device_predicate("d")
    if s_sql: where.append(f"({s_sql})"); params.extend(s_params)
    if vendor: where.append("LOWER(COALESCE(d.vendor, '')) = ?"); params.append(vendor)
    if role: where.append("LOWER(COALESCE(d.role, '')) = ?"); params.append(role)
    if status == "online": where.append("LOWER(COALESCE(d.status, '')) IN ('online', 'up')")
    elif status == "offline": where.append("LOWER(COALESCE(d.status, '')) NOT IN ('online', 'up')")
    elif status: where.append("LOWER(COALESCE(d.status, '')) = ?"); params.append(status)
    if site:
        ns = site.lower()
        where.append("(LOWER(COALESCE(d.site, '')) = ? OR LOWER(COALESCE(d.site_id, '')) = ? OR EXISTS (SELECT 1 FROM sites s WHERE (LOWER(s.id) = ? OR LOWER(s.site_code) = ? OR LOWER(s.site_name) = ?) AND (LOWER(COALESCE(d.site_id, '')) IN (LOWER(s.id), LOWER(s.site_code)) OR LOWER(COALESCE(d.site, '')) IN (LOWER(s.id), LOWER(s.site_code), LOWER(s.site_name)))))")
        params.extend([ns] * 5)
    cat_expr = "LOWER(COALESCE(NULLIF(BTRIM(pa.device_category), ''), NULLIF(BTRIM(d.device_category), ''), ''))"
    if category:
        cvals = _CATEGORY_VALUES.get(category, (category,))
        clause = f"{cat_expr} IN ({','.join('?' for _ in cvals)})"
        params.extend(cvals)
        if (f_roles := _LEGACY_ROLES.get(category, ())):
            clause = f"({clause} OR ({cat_expr} = '' AND LOWER(BTRIM(COALESCE(d.role, ''))) IN ({','.join('?' for _ in f_roles)})))"
            params.extend(f_roles)
        where.append(clause)
    try:
        with get_db_connection() as conn:
            rows = conn.execute(f"SELECT d.hostname, d.vendor, d.role, d.status, d.site, d.model, {cat_expr} AS device_category FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE {' AND '.join(where)} ORDER BY d.hostname ASC", tuple(params)).fetchall()
    except Exception as exc:
        logger.warning("Concise device count query failed: %s", type(exc).__name__)
        return _resp("device_count_summary", "暂时无法验证当前授权范围内的 CMDB 设备数量，请稍后重试。", status="error", entity_updates={"last_module": "device_count_summary"})
    total = len(rows)
    online = sum(1 for r in rows if str(r[3] or "").lower() in {"online", "up"})
    offline = total - online
    fparts = [p for p in (vendor.upper() if vendor else None, {"switch": "交换机", "router": "路由器", "firewall": "防火墙"}.get(category, category), role, status, site) if p]
    scope_desc = f"{copilot_scope.scope_label()}（筛选：{' · '.join(fparts)}）" if fparts else copilot_scope.scope_label()
    if total == 0:
        summary = f"PostgreSQL `devices` 当前快照中，**{scope_desc}** 条件下没有匹配的 CMDB 设备记录（0 台）。\n\n> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。"
    else:
        v_str = "、".join(f"{k} {v} 台（{v / total * 100:.1f}%）" for k, v in Counter(str(r[1] or "未知") for r in rows).most_common(6))
        r_str = "、".join(f"{k} {v} 台" for k, v in Counter(str(r[2] or "未知") for r in rows).most_common(6))
        s_str = "、".join(f"{k} {v} 台" for k, v in Counter(str(r[4] or "未分配") for r in rows).most_common(6))
        lines = [f"PostgreSQL `devices` 当前快照中，**{scope_desc}** 匹配 **{total} 台**CMDB 设备（在线 **{online}** 台，其他状态 **{offline}** 台）：", "", f"- **厂商分布**：{v_str}", f"- **角色分布**：{r_str}", f"- **站点分布**：{s_str}"]
        if total <= 10 and fparts: lines.append(f"- **匹配设备**：{'、'.join(f'`{r[0]}`' for r in rows[:10])}")
        lines.extend(["", "> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。如需展开某厂商/站点明细或进一步排查，可直接追问。"])
        summary = "\n".join(lines)
    return _resp("device_count_summary", summary, matched_count=total, status="success" if total else "empty", citations=[_cite("Nexora CMDB devices", "devices")], entity_updates={"last_module": "device_count_summary", "active_device": None}, fact_note=f"{scope_desc} 的 CMDB 快照匹配 {total} 台设备（在线 {online} / 其他状态 {offline}）")

def execute_module_bus_query(module: str, query: str, entities: Dict[str, Any], *, roles: Optional[Sequence[str]] = None, actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    eff_mod = "credentials_meta" if (module == "cmdb_base" and ("凭据" in query.lower() or "credential" in query.lower())) else module
    if eff_mod not in _MODULE_REQUIRED_ENTITLEMENTS:
        ok, live_rev, _status, reason = copilot_scope.check_ai_entitlement()
        if not ok:
            return _license_denied_response(eff_mod, reason, live_rev)
        return _resp(module, "## 本地只读查询\n\n暂未匹配到对应模块动作。", denied=True, status="denied", error_code="UNKNOWN_MODULE", citations=[])
    req_mods = _MODULE_REQUIRED_ENTITLEMENTS[eff_mod]
    ok, live_rev, lic_status, reason = copilot_scope.check_modules_entitlement(req_mods)
    if not ok:
        return _license_denied_response(eff_mod, reason, live_rev)
    if module in {"overview", "change_orders", "capacity_summary"}:
        if not (str((actor or {}).get("id") or (actor or {}).get("user_id") or "").strip() and str((actor or {}).get("role") or "").strip()):
            return _scoped_query_denied(module, "actor_unavailable")
        if copilot_scope.current_scope() is None:
            return _scoped_query_denied(module, "scope_unbound")
    if entities.get("scope_mode") == "ambiguous":
        bullets = "\n".join(f"- `{c}`" for c in (entities.get("ambiguous_candidates") or []))
        return _resp(module, f"## 请确认目标设备\n\n上一轮结果包含多个候选设备，为避免查错对象，请指明您要查询哪一台：\n\n{bullets}\n\n> 未调用外部模型（0 Token）。")
    eff_roles = roles or ([str(actor.get("role"))] if isinstance(actor, dict) and actor.get("role") else None)
    if not check_module_access(eff_roles, eff_mod):
        return _denied_response(eff_mod, _MODULE_LABELS.get(eff_mod, eff_mod))
    device = entities.get("device")
    device_hint = (device.get("hostname") if device else None) or entities.get("explicit_ip")
    direct = {
        "overview": lambda: _query_overview(actor, status=lic_status), "device_count_summary": lambda: _query_device_count_summary(query, entities),
        "device_profile": lambda: _query_device_profile(entities, status=lic_status), "pam_sessions": lambda: _query_pam_sessions(query, entities),
        "racks": lambda: _query_racks(entities), "config_drift": lambda: _query_config_drift_or_compliance("config_drift", entities),
        "compliance": lambda: _query_config_drift_or_compliance("compliance", entities), "automation_inspections": lambda: _query_automation_inspections(query),
        "change_orders": lambda: _query_change_orders(query, entities, actor), "cmdb_base": lambda: _query_cmdb_base(query),
        "platform_audit": _query_platform_audit,
    }
    result: Optional[Dict[str, Any]] = None
    if module in direct:
        result = direct[module]()
    elif module == "ipam_prefix":
        res = query_ipam_prefix_usage(query, prefix_hint=entities.get("prefix"), actor=actor)
        result = {**res, "module": "ipam_prefix", "entity_updates": {"active_prefix": entities.get("prefix"), "last_module": "ipam_prefix"}, "fact_note": f"IPAM 匹配 {res.get('matched_count', 0)} 个网段"}
    elif module in {"topology_neighbors", "interface_anomalies", "config_changes"}:
        local_wrapped = {
            "topology_neighbors": (query_topology_neighbors, "拓扑链路", "条", "topology_links"),
            "interface_anomalies": (query_interface_anomalies, "接口匹配", "个", "interfaces"),
            "config_changes": (query_recent_config_changes, "近期配置记录", "条", "config_backups"),
        }
        fn, label, unit, src = local_wrapped[module]
        res = fn(query, device_hint=device_hint)
        updates: Dict[str, Any] = {"last_module": module, **({"active_device": device} if device else {})}
        result = _wrap_local_query_result(module, res, entity_updates=updates, fact_note=f"{entities.get('scope_label')} {label} {res.get('matched_count', 0)} {unit}", default_source=src)
    elif module == "capacity_summary":
        if copilot_scope.current_scope() is None or copilot_scope.is_restricted():
            return _scoped_query_denied("capacity_summary", "rack_scope_filter_unavailable")
        racks_res = _query_racks({"scope_label": entities.get("scope_label") or "全网"})
        if racks_res.get("status") == "error":
            return {**racks_res, "module": "capacity_summary", "entity_updates": {"last_module": "capacity_summary"}, "fact_note": "容量汇总未完成：机柜数据不可验证"}
        ipam_res = query_ipam_prefix_usage(query, actor=actor)
        if ipam_res.get("denied") or ipam_res.get("status") in {"error", "unknown", "stale"}:
            return {**ipam_res, "module": "capacity_summary", "summary": ipam_res.get("summary") or "容量查询的 IPAM 资源范围未获验证，本次未合并其他汇总。", "entity_updates": {"last_module": "capacity_summary"}, "fact_note": "容量汇总未完成：IPAM 范围或状态不可验证"}
        result = _resp("capacity_summary", racks_res["summary"] + "\n\n---\n\n" + ipam_res["summary"], matched_count=racks_res["matched_count"] + ipam_res["matched_count"], citations=racks_res["citations"] + ipam_res["citations"], entity_updates={"last_module": "capacity_summary"}, fact_note="容量概览（机柜 + IPAM）", status="partial" if ipam_res.get("status") == "partial" else ("success" if (racks_res["matched_count"] or ipam_res["matched_count"]) else "empty"), scope=ipam_res.get("scope") or copilot_scope.scope_label(), source=["racks", "prefixes/ip_addresses"], observed_at=ipam_res.get("observed_at"), freshness=ipam_res.get("freshness") or "unknown", coverage={"racks_count": racks_res["matched_count"], "ipam": ipam_res.get("coverage")}, truncated=bool(ipam_res.get("truncated")), error_code=ipam_res.get("error_code"), evidence=list(ipam_res.get("evidence") or []), source_evidence=ipam_res.get("source_evidence") or [])
    if result is None:
        return _resp(module, "## 本地只读查询\n\n暂未匹配到对应模块动作。", denied=True, status="denied", error_code="UNKNOWN_MODULE", citations=[])
    ok_after, rev_after, _status_after, reason_after = copilot_scope.check_modules_entitlement(req_mods)
    if not ok_after:
        return _license_denied_response(eff_mod, reason_after, rev_after)
    if rev_after != live_rev:
        return _license_denied_response(eff_mod, "policy_revision_changed_mid_request", rev_after)
    result["policy_revision"] = rev_after
    return result
