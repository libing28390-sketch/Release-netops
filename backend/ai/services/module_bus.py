"""13-Module Unified Read-Only Zero-Token Capability Bus for Nexora Copilot.

Provides concise, question-matched, RBAC-enforced, read-only PostgreSQL query
handlers spanning Nexora's 13 top-level modules (12 operational control-plane
modules + AI Center):
  0. Overview (homepage summary)
  1. Operations Workbench / Terminal Access & PAM (`pam_sessions`)
  2. Real-Time Monitoring (`devices`, `interfaces`, `topology_links`)
  3. Alarm Management (`alert_events`)
  4. Assets & Config (`devices` single profile card, `physical_assets`)
  5. DCIM Infrastructure (`racks`, `odf`, spatial placement)
  6. CMDB Base Data (`sites`, `vlans`, `credentials` metadata-only)
  7. IPAM (`prefixes`, `ip_addresses`)
  8. Configuration Management (`config_backups`, `config_drift_results`, `compliance_findings`)
  9. Automation (`inspection_runs`, `scheduled_jobs`)
  10. Tickets & Change Orders (`change_orders`)
  11. Capacity & Reports (high-utilization racks & prefixes)
  12. Platform Management (`users`, `audit_logs` — admin-gated)
  (Plus AI Center itself as the 13th top-level module hosting Copilot/RAG/Security)

Every handler returns:
  {
    "module": str,
    "matched_count": int,
    "summary": str,              # Concise, direct Markdown answer
    "citations": list[dict],
    "entity_updates": dict,      # Updates merged into conversation entity memory
    "fact_note": str,            # Compact 1-line fact for downstream LLM reasoning
    "denied": bool,              # True if RBAC denied (0 tokens)
  }
"""

from __future__ import annotations

import logging
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from ai.security.sanitizer import sanitize_data
from ai.services import copilot_scope
from ai.services.entity_context import lookup_device_in_db
from ai.services.intent_parser import extract_asset_filters
from ai.services.local_ops_queries import (
    query_interface_anomalies,
    query_ipam_prefix_usage,
    query_recent_config_changes,
    query_topology_neighbors,
)
from core.rbac import authorize_resource
from database.core import get_db_connection
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate as rack_device_scope_predicate

logger = logging.getLogger(__name__)

# Module-level RBAC requirements (coarse role names normalized lowercase).
_MODULE_ALLOWED_ROLES: Dict[str, frozenset[str]] = {
    "overview": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "device_profile": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "pam_sessions": frozenset({"administrator", "admin", "operator", "change requester"}),
    "topology_neighbors": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "interface_anomalies": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "racks": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "ipam_prefix": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "cmdb_base": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "credentials_meta": frozenset({"administrator", "admin", "operator"}),
    "config_changes": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "config_drift": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "compliance": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "outage_investigation": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "automation_inspections": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "change_orders": frozenset({"administrator", "admin", "operator", "viewer", "change requester"}),
    "capacity_summary": frozenset({"administrator", "admin", "operator", "viewer", "user"}),
    "platform_audit": frozenset({"administrator", "admin"}),
}


def check_module_access(roles: Optional[Sequence[str]], module: str) -> bool:
    """Enforce read-only RBAC before executing any module query."""
    allowed = _MODULE_ALLOWED_ROLES.get(module)
    if not allowed:
        return True
    normalized = {str(r or "").strip().lower() for r in (roles or []) if str(r or "").strip()}
    if not normalized:
        # Backward compatibility when internal callers omit roles in unit tests.
        return True
    return bool(normalized & allowed)


def _days_from_query(query: str, default_days: int = 7) -> int:
    q = str(query or "").lower()
    if any(m in q for m in ("今天", "今日", "24小时", "24h", "当天")):
        return 1
    if any(m in q for m in ("昨天", "昨日", "48小时")):
        return 2
    if any(m in q for m in ("30天", "一个月", "本月", "近一月")):
        return 30
    return default_days


def _device_scope_label(entities: Dict[str, Any], device: Optional[Dict[str, Any]] = None) -> str:
    """Return a range label that cannot widen an authenticated query to global."""

    if device:
        hostname = str(device.get("hostname") or "").strip()
        ip_address = str(device.get("ip_address") or "").strip()
        if hostname and ip_address:
            return f"{hostname} ({ip_address})"
        if hostname or ip_address:
            return hostname or ip_address

    requested = str(entities.get("scope_label") or "").strip()
    if copilot_scope.is_restricted():
        if requested and requested not in {"全网", "所有", "全部"}:
            return f"{copilot_scope.scope_label()}（筛选：{requested}）"
        return copilot_scope.scope_label()
    return requested or copilot_scope.scope_label()


def _scope_unsupported_response(module: str) -> Dict[str, Any]:
    """Fail closed when a restricted actor reaches a module without device scope."""

    return {
        "module": module,
        "matched_count": 0,
        "denied": True,
        "status": "restricted",
        "summary": (
            f"## 查询范围受限\n\n"
            f"当前账号只能查看授权设备范围，模块 **{module}** 暂不支持该范围过滤；本次未执行查询。"
        ),
        "citations": [],
        "entity_updates": {},
        "fact_note": "",
    }


def _unavailable_target_response(module: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    """Avoid turning a stale or inaccessible explicit target into a broader query."""

    target = str(
        entities.get("explicit_ip")
        or entities.get("explicit_hostname")
        or entities.get("scope_label")
        or "目标设备"
    )
    return {
        "module": module,
        "matched_count": 0,
        "denied": False,
        "status": "empty",
        "summary": (
            f"## 目标设备不可用\n\n"
            f"目标 **`{target}`** 在当前可见范围内没有可查询的 CMDB 记录；可能未纳管，或不在当前授权范围内。"
        ),
        "citations": [],
        "entity_updates": {},
        "fact_note": "",
    }


def _denied_response(module: str, label: str) -> Dict[str, Any]:
    return {
        "module": module,
        "status": "denied",
        "matched_count": 0,
        "denied": True,
        "summary": (
            f"## 权限提示\n\n"
            f"当前账号缺少 **{label}** 的只读查看权限，已按安全策略拦截查询（未调用外部模型，0 Token）。"
            f"如需访问，请联系管理员在「平台管理 → 用户与权限」中授权。"
        ),
        "citations": [],
        "entity_updates": {},
        "fact_note": "",
    }


def _scoped_query_denied(module: str, reason: str) -> Dict[str, Any]:
    """Fail closed for scope-sensitive bus queries without actor/scope binding."""
    bound = copilot_scope.current_scope() is not None
    scope_label = copilot_scope.scope_label() if bound else "未知授权范围"
    return {
        "module": module,
        "matched_count": 0,
        "status": "denied",
        "denied": True,
        "scope_status": "unknown",
        "scope": scope_label,
        "source": [],
        "observed_at": None,
        "freshness": "unknown",
        "coverage": {"complete": False, "query_performed": False},
        "truncated": False,
        "error_code": reason,
        "evidence": [],
        "source_evidence": [],
        "summary": f"## 查询范围未知\n\n无法确认当前账号的 {scope_label} 及资源授权；本次未查询数据。",
        "citations": [],
        "entity_updates": {},
        "fact_note": "授权范围未知，未执行查询",
    }


def _local_query_status(result: Dict[str, Any]) -> str:
    """Normalize local query outcomes without treating missing rows as proof."""
    if result.get("denied"):
        return "denied"
    status = str(result.get("status") or "").strip().lower()
    if status in {"restricted"}:
        return "denied"
    if status in {"failed", "failure"}:
        return "error"
    if status == "partial_failed":
        status = "partial"
    freshness = str(result.get("freshness") or "").strip().lower()
    if status in {"success", "partial"} and freshness in {"stale", "expired", "historical"}:
        return "stale"
    if status in {"success", "partial"} and freshness not in {"fresh", "recent", "current"}:
        return "unknown"
    if status in {"success", "empty", "partial", "error", "timeout", "denied", "unknown", "stale"}:
        return status
    if result.get("error_code"):
        return "error"
    try:
        if int(result.get("matched_count") or 0) > 0:
            return "success" if freshness in {"fresh", "recent", "current"} else "unknown"
    except (TypeError, ValueError):
        pass
    # Older local query implementations do not distinguish successful empty
    # reads from failures. Keep those results ungrounded until they provide an
    # explicit outcome instead of guessing from an empty row count.
    return "unknown"


def _wrap_local_query_result(
    module: str,
    result: Dict[str, Any],
    *,
    entity_updates: Dict[str, Any],
    fact_note: str,
    default_source: str,
) -> Dict[str, Any]:
    """Preserve source evidence and fail closed on legacy/unknown outcomes."""
    status = _local_query_status(result)
    denied = status == "denied"
    citations = result.get("citations") or []
    if status in {"denied", "error", "timeout", "unknown", "stale"}:
        citations = []
    wrapped: Dict[str, Any] = {
        "module": module,
        "matched_count": int(result.get("matched_count") or 0),
        "status": status,
        "denied": denied,
        "summary": result.get("summary") or "本地只读查询没有返回可核实结果。",
        "citations": citations,
        "entity_updates": entity_updates,
        "fact_note": fact_note,
        "scope": result.get("scope") or copilot_scope.scope_label(),
        "source": result.get("source") or default_source,
        "observed_at": result.get("observed_at"),
        "freshness": result.get("freshness") or "unknown",
        "coverage": result.get("coverage"),
        "truncated": result.get("truncated"),
        "error_code": result.get("error_code"),
        "evidence": result.get("evidence") or [],
    }
    if result.get("scope_status") is not None:
        wrapped["scope_status"] = result["scope_status"]
    for key in ("data", "evidence_id", "evidence_ids", "source_evidence", "tool_results"):
        if key in result:
            wrapped[key] = result[key]
    return wrapped


def _query_overview(actor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Module 0: scope-bound overview; unknown device scope never falls back to global."""
    if not isinstance(actor, dict) or not copilot_scope.current_scope():
        return _scoped_query_denied("overview", "actor_or_scope_unbound")

    scope_label = copilot_scope.scope_label()
    scope_sql, scope_params = copilot_scope.device_predicate("d")
    device_filter = f" AND ({scope_sql})" if scope_sql else ""
    total_dev = online_dev = active_alerts = critical_alerts = 0
    recent_runs = success_runs = 0
    restricted = copilot_scope.is_restricted()
    inspection_status = "unknown" if restricted else "empty"
    inspection_error = None
    now = datetime.now(timezone.utc).isoformat()
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*),
                       SUM(CASE WHEN LOWER(COALESCE(d.status, '')) IN ('online', 'up') THEN 1 ELSE 0 END)
                FROM devices d WHERE 1=1
                """ + device_filter,
                tuple(scope_params),
            ).fetchone()
            if row:
                total_dev = int(row[0] or 0)
                online_dev = int(row[1] or 0)

            alert_scope_sql, alert_scope_params = copilot_scope.device_predicate("d")
            alert_filter = f" AND ({alert_scope_sql})" if alert_scope_sql else ""
            arow = conn.execute(
                """
                SELECT COUNT(*),
                       SUM(CASE WHEN LOWER(COALESCE(a.severity, '')) IN ('critical', 'high', 'emergency') THEN 1 ELSE 0 END)
                FROM alert_events a
                JOIN devices d ON d.id = a.device_id
                WHERE COALESCE(a.resolved_at, '') = ''
                """ + alert_filter,
                tuple(alert_scope_params),
            ).fetchone()
            if arow:
                active_alerts = int(arow[0] or 0)
                critical_alerts = int(arow[1] or 0)

            # inspection_runs only stores aggregate run scope and totals, not
            # device-level run membership. A site/tenant viewer must not see its
            # cross-scope totals presented as a scoped result.
            if not restricted:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
                irow = conn.execute(
                    """
                    SELECT COUNT(*), SUM(CASE WHEN LOWER(COALESCE(status, '')) IN ('completed', 'success') THEN 1 ELSE 0 END)
                    FROM inspection_runs WHERE started_at >= ?
                    """,
                    (cutoff,),
                ).fetchone()
                if irow:
                    recent_runs = int(irow[0] or 0)
                    success_runs = int(irow[1] or 0)
                    inspection_status = "success" if recent_runs else "empty"
    except Exception as exc:
        logger.warning("Overview query failed: %s", type(exc).__name__)
        return {
            "module": "overview", "matched_count": 0, "status": "error",
            "denied": False, "scope": scope_label, "source": ["devices", "alert_events", "inspection_runs"],
            "observed_at": now, "freshness": "unknown",
            "coverage": {"complete": False, "query_performed": False}, "truncated": False,
            "error_code": "OVERVIEW_QUERY_FAILED", "evidence": [],
            "source_evidence": [{
                "status": "error", "source": "overview", "scope": scope_label,
                "evidence_ids": [], "data": [], "observed_at": now,
                "freshness": "unknown", "coverage": {"complete": False},
                "truncated": False, "error_code": "OVERVIEW_QUERY_FAILED",
            }],
            "summary": f"## 网络总览\n\n{scope_label}的数据读取失败，本次没有可核实的统计结果。",
            "citations": [], "entity_updates": {"last_module": "overview"},
            "fact_note": f"{scope_label} overview 查询失败",
        }

    online_pct = round((online_dev / total_dev) * 100, 1) if total_dev else 0.0
    lines = [
        f"## Nexora 运行总览（{scope_label}，本地只读）",
        "",
        f"- **CMDB 在线设备**：**{online_pct}%**（{online_dev} / {total_dev} 台）",
        f"- **未恢复告警**：**{active_alerts}** 条（严重/高级别 **{critical_alerts}** 条）",
    ]
    if inspection_status == "unknown":
        lines.append("- **近 24 小时巡检**：未知（巡检表只有跨范围汇总，本次未返回全局统计）")
    else:
        lines.append(f"- **近 24 小时巡检任务**：共 **{recent_runs}** 次（成功 **{success_runs}** 次）")
    lines.extend([
        "",
        "> 设备与告警数字按当前设备授权范围查询；它们是 PostgreSQL 中的状态记录，不等同于实时探测。",
    ])
    source_evidence = [
        {
            "status": "success" if total_dev else "empty", "source": "PostgreSQL devices",
            "scope": scope_label, "evidence_ids": [],
            "data": {"total_devices": total_dev, "online_devices": online_dev, "online_pct": online_pct},
            "observed_at": now, "freshness": "unknown",
            "coverage": {"complete": True, "visible_device_count": total_dev},
            "truncated": False, "error_code": None,
        },
        {
            "status": "success" if active_alerts else "empty", "source": "PostgreSQL alert_events",
            "scope": scope_label, "evidence_ids": [],
            "data": {"active_alerts": active_alerts, "critical_alerts": critical_alerts},
            "observed_at": now, "freshness": "unknown",
            "coverage": {"complete": True, "device_scope_applied": True},
            "truncated": False, "error_code": None,
        },
        {
            "status": inspection_status, "source": "PostgreSQL inspection_runs",
            "scope": scope_label, "evidence_ids": [],
            "data": {"recent_runs": recent_runs, "success_runs": success_runs} if inspection_status != "unknown" else {},
            "observed_at": now, "freshness": "unknown",
            "coverage": {"complete": inspection_status != "unknown", "reason": "run totals are not device-scoped" if inspection_status == "unknown" else None},
            "truncated": False, "error_code": inspection_error,
        },
    ]
    status = "partial" if inspection_status == "unknown" else "empty" if not total_dev and not active_alerts and not recent_runs else "success"
    citations = [
        {"document": "Nexora devices", "document_id": "devices", "trust": "system"},
        {"document": "Nexora alert_events", "document_id": "alert_events", "trust": "system"},
    ]
    if inspection_status in {"success", "empty"}:
        citations.append({"document": "Nexora inspection_runs", "document_id": "inspection_runs", "trust": "system"})
    return {
        "module": "overview", "matched_count": total_dev, "status": status,
        "denied": False, "scope": scope_label,
        "source": ["devices", "alert_events", "inspection_runs"],
        "observed_at": now, "freshness": "unknown",
        "coverage": {"visible_devices": total_dev, "alerts_complete": True, "inspections_complete": inspection_status != "unknown"},
        "truncated": False, "error_code": None,
        "evidence": [dict(item) for item in source_evidence], "source_evidence": source_evidence,
        "summary": "\n".join(lines), "citations": citations,
        "entity_updates": {"last_module": "overview"},
        "fact_note": f"{scope_label}: {online_dev}/{total_dev} CMDB 在线记录，未恢复告警 {active_alerts} 条",
    }


def _query_device_profile(entities: Dict[str, Any]) -> Dict[str, Any]:
    """Module 4/6: Concise single-device profile card (e.g. '1.1.1.1 这台设备的信息')."""
    device = entities.get("device")
    if device and copilot_scope.current_scope() is not None:
        device_id = str(device.get("id") or "").strip() if isinstance(device, dict) else ""
        device = lookup_device_in_db(device_id=device_id) if device_id else None
    explicit_ip = entities.get("explicit_ip")
    if not device:
        target = explicit_ip or entities.get("explicit_hostname") or entities.get("scope_label") or "目标设备"
        return {
            "module": "device_profile",
            "matched_count": 0,
            "denied": False,
            "status": "empty",
            "summary": (
                f"## 设备档案查询\n\n"
                f"当前查询范围内未找到 **`{target}`** 的 CMDB 设备记录；它可能未纳管，或不在当前授权范围内。\n\n"
                f"> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。"
            ),
            "citations": [] if copilot_scope.current_scope() is not None else [{"document": "Nexora CMDB devices", "document_id": "devices", "trust": "system"}],
            "entity_updates": {"last_module": "device_profile"},
            "fact_note": "",
        }

    # Optionally enrich with rack & active alert count (still 0 Token, read-only).
    rack_info = "-"
    active_alert_count = 0
    try:
        with get_db_connection() as conn:
            arow = conn.execute(
                "SELECT COUNT(*) FROM alert_events WHERE device_id = ? AND COALESCE(resolved_at, '') = ''",
                (device["id"],),
            ).fetchone()
            if arow:
                active_alert_count = int(arow[0] or 0)
            prow = conn.execute(
                """
                SELECT pa.rack, pa.rack_unit
                FROM physical_assets pa
                JOIN devices d ON d.asset_id = pa.id
                WHERE d.id = ? LIMIT 1
                """,
                (device["id"],),
            ).fetchone()
            if prow and (prow[0] or prow[1]):
                rack_info = f"{prow[0] or '-'} / {prow[1] or '-'}"
    except Exception:
        pass

    safe = sanitize_data(device)
    label = f"{safe.get('hostname') or '-'} ({safe.get('ip_address') or '-'})"
    lines = [
        f"## 设备档案：{label}",
        f"查询对象：`{label}` · 来源：CMDB 只读快照（0 Token）",
        "",
        "| 字段 | 值 |",
        "|---|---|",
        f"| 主机名 | `{safe.get('hostname') or '-'}` |",
        f"| 管理 IP | `{safe.get('ip_address') or '-'}` |",
        f"| 厂商 / 平台 | {safe.get('vendor') or '-'} / `{safe.get('platform') or '-'}` |",
        f"| 型号 / 版本 | {safe.get('model') or '-'} / `{safe.get('version') or '-'}` |",
        f"| 角色 / 状态 | {safe.get('role') or '-'} / **{safe.get('status') or '-'}** |",
        f"| 站点 / 机柜 U 位 | {safe.get('site') or '-'} / {rack_info} |",
        f"| 当前未恢复告警 | **{active_alert_count}** 条 |",
        "",
        "> 已锁定当前对话焦点设备，可直接继续追问：「这台设备最近登录了几次」「它有告警吗」「最近配置改过吗」「上联连着谁」（全程 0 Token）。",
    ]
    return {
        "module": "device_profile",
        "matched_count": 1,
        "denied": False,
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora CMDB devices", "document_id": "devices", "trust": "system"}],
        "entity_updates": {
            "active_device": device,
            "active_vendor": str(device.get("vendor") or "").lower() or None,
            "active_site": device.get("site") or None,
            "last_module": "device_profile",
        },
        "fact_note": f"设备 {label}，{safe.get('vendor')} {safe.get('model')}，状态 {safe.get('status')}，未恢复告警 {active_alert_count} 条",
    }


def _query_pam_sessions(query: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    """Module 1: Operations Workbench / PAM login count & session audit (0 Token)."""
    days = _days_from_query(query, default_days=7)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    device = entities.get("device")
    explicit_ip = entities.get("explicit_ip")
    scope_label = entities.get("scope_label") or "全网"

    rows: List[Dict[str, Any]] = []
    total_count = 0
    active_count = 0
    try:
        with get_db_connection() as conn:
            where = ["created_at >= ?"]
            params: List[Any] = [cutoff]
            if device:
                clauses = []
                if device.get("id"):
                    clauses.append("device_id = ?")
                    params.append(device["id"])
                if device.get("ip_address"):
                    clauses.append("target_ip = ?")
                    params.append(device["ip_address"])
                if device.get("hostname"):
                    clauses.append("LOWER(COALESCE(target_hostname, '')) = ?")
                    params.append(str(device["hostname"]).lower())
                if clauses:
                    where.append(f"({' OR '.join(clauses)})")
            elif explicit_ip:
                where.append("target_ip = ?")
                params.append(explicit_ip)

            where_sql = " AND ".join(where)
            cnt_row = conn.execute(
                f"""
                SELECT COUNT(*),
                       SUM(CASE WHEN LOWER(COALESCE(status, '')) IN ('active', 'connected', 'connecting') THEN 1 ELSE 0 END)
                FROM pam_sessions WHERE {where_sql}
                """,
                tuple(params),
            ).fetchone()
            if cnt_row:
                total_count = int(cnt_row[0] or 0)
                active_count = int(cnt_row[1] or 0)

            raw = conn.execute(
                f"""
                SELECT created_at, requester_username, login_username, session_kind,
                       target_hostname, target_ip, status, command_count, risk_level
                FROM pam_sessions
                WHERE {where_sql}
                ORDER BY created_at DESC LIMIT 15
                """,
                tuple(params),
            ).fetchall()
            for r in raw:
                rows.append({
                    "time": str(r[0] or "-")[:19].replace("T", " "),
                    "user": str(r[1] or "-"),
                    "login_as": str(r[2] or "-"),
                    "kind": str(r[3] or "ssh"),
                    "target": str(r[4] or r[5] or "-"),
                    "status": str(r[6] or "-"),
                    "cmds": int(r[7] or 0),
                    "risk": str(r[8] or "low"),
                })
    except Exception as exc:
        logger.warning("PAM session query failed: %s", type(exc).__name__)
        return {
            "module": "pam_sessions",
            "matched_count": 0,
            "denied": False,
            "summary": "## 操作工作台（PAM）登录记录\n\n本地 PAM 会话表只读查询失败，请稍后重试。",
            "citations": [{"document": "Nexora PAM sessions", "document_id": "pam_sessions", "trust": "system"}],
            "entity_updates": {"last_module": "pam_sessions"},
            "fact_note": "",
        }

    safe_rows = sanitize_data(rows)
    verdict = (
        f"查询范围：**{scope_label}** · 最近 **{days}** 天共登录 **{total_count}** 次（当前活跃会话 **{active_count}** 个）。"
    )
    lines = ["## 操作工作台（PAM）登录审计（本地只读）", "", verdict]
    if safe_rows:
        lines.extend([
            "",
            "| 时间 | 平台用户 | 登录账号 | 方式 | 目标设备 | 状态 | 命令数 | 风险 |",
            "|---|---|---|---|---|---|---:|---|",
        ])
        for item in safe_rows:
            lines.append(
                f"| {item['time']} | {item['user']} | {item['login_as']} | {item['kind']} | {item['target']} | {item['status']} | {item['cmds']} | {item['risk']} |"
            )
    else:
        lines.append("\n该时间范围内无登录记录。")
    lines.append("\n> 数据来源：PostgreSQL `pam_sessions` 只读快照（0 Token）。")

    updates: Dict[str, Any] = {"last_module": "pam_sessions"}
    if device:
        updates["active_device"] = device
    return {
        "module": "pam_sessions",
        "matched_count": total_count,
        "denied": False,
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora PAM sessions", "document_id": "pam_sessions", "trust": "system"}],
        "entity_updates": updates,
        "fact_note": f"{scope_label} 最近 {days} 天 PAM 登录 {total_count} 次（活跃 {active_count}）",
    }


def _query_racks(entities: Dict[str, Any]) -> Dict[str, Any]:
    """Module 4: Rack location for a device or rack U-space utilization."""
    device = entities.get("device")
    site = entities.get("site")
    rows: List[Dict[str, Any]] = []
    try:
        with get_db_connection() as conn:
            if device:
                prow = conn.execute(
                    """
                    SELECT hostname, site_id, rack, rack_unit, vendor, model
                    FROM physical_assets
                    WHERE LOWER(COALESCE(hostname, '')) = ? LIMIT 1
                    """,
                    (str(device.get("hostname") or "").lower(),),
                ).fetchone()
                if prow and (prow[2] or prow[3]):
                    summary = (
                        f"## 机柜与 U 位信息\n\n"
                        f"查询对象：**{entities['scope_label']}**\n\n"
                        f"- 所在机柜：**{prow[2] or '未登记'}**\n"
                        f"- U 位：**{prow[3] or '未登记'}**\n"
                        f"- 站点：`{prow[1] or device.get('site') or '-'}`\n\n"
                        f"> 数据来源：PostgreSQL `physical_assets` 只读快照（0 Token）。"
                    )
                else:
                    summary = (
                        f"## 机柜与 U 位信息\n\n"
                        f"查询对象：**{entities['scope_label']}** — 资产表中暂未登记该设备的机柜/U 位信息。\n\n"
                        f"> 数据来源：PostgreSQL `physical_assets` 只读快照（0 Token）。"
                    )
                return {
                    "module": "racks",
                    "matched_count": 1 if (prow and prow[2]) else 0,
                    "denied": False,
                    "summary": summary,
                    "citations": [{"document": "Nexora physical_assets", "document_id": "physical_assets", "trust": "system"}],
                    "entity_updates": {"active_device": device, "last_module": "racks"},
                    "fact_note": f"{entities['scope_label']} 机柜={prow[2] if prow else '未登记'}",
                }

            params: List[Any] = []
            where = ""
            if site:
                where = "WHERE LOWER(COALESCE(datacenter, '')) LIKE ? OR LOWER(COALESCE(rack_code, '')) LIKE ?"
                params.extend([f"%{site.lower()}%", f"%{site.lower()}%"])
            raw = conn.execute(
                f"""
                SELECT rack_code, rack_name, datacenter, room, total_u, used_u, available_u
                FROM racks {where}
                ORDER BY available_u ASC LIMIT 20
                """,
                tuple(params),
            ).fetchall()
            for r in raw:
                total_u = int(r[4] or 42)
                used_u = int(r[5] or 0)
                avail_u = int(r[6] if r[6] is not None else max(0, total_u - used_u))
                rows.append({
                    "code": str(r[0] or "-"),
                    "name": str(r[1] or "-"),
                    "dc": str(r[2] or r[3] or "-"),
                    "total_u": total_u,
                    "used_u": used_u,
                    "avail_u": avail_u,
                    "pct": round((used_u / total_u) * 100, 1) if total_u else 0.0,
                })
    except Exception as exc:
        logger.warning("Rack query failed: %s", type(exc).__name__)

    if not rows:
        return {
            "module": "racks",
            "matched_count": 0,
            "denied": False,
            "summary": f"## 机柜与 U 位统计（本地只读）\n\n查询范围：**{entities['scope_label']}** — 暂未查到机柜记录（0 Token）。",
            "citations": [{"document": "Nexora racks", "document_id": "racks", "trust": "system"}],
            "entity_updates": {"last_module": "racks"},
            "fact_note": "机柜 0 条",
        }
    total_avail = sum(r["avail_u"] for r in rows)
    lines = [
        "## 机柜与 U 位容量（本地只读）",
        f"查询范围：**{entities['scope_label']}** · 共 **{len(rows)}** 个机柜，合计剩余可用 **{total_avail} U**。",
        "",
        "| 机柜编号 | 名称 | 机房 | 总 U | 已用 U | 剩余 U | 占用率 |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(f"| `{r['code']}` | {r['name']} | {r['dc']} | {r['total_u']} | {r['used_u']} | {r['avail_u']} | {r['pct']}% |")
    lines.append("\n> 数据来源：PostgreSQL `racks` 只读快照（0 Token）。")
    return {
        "module": "racks",
        "matched_count": len(rows),
        "denied": False,
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora racks", "document_id": "racks", "trust": "system"}],
        "entity_updates": {"last_module": "racks"},
        "fact_note": f"共 {len(rows)} 个机柜，剩余 {total_avail}U",
    }


def _query_config_drift_or_compliance(kind: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    """Return scoped scan evidence without asserting freshness we cannot prove."""
    device = entities.get("device") if isinstance(entities.get("device"), dict) else None
    if copilot_scope.current_scope() is None:
        return {
            "module": kind, "status": "denied", "drift_status": "unknown",
            "matched_count": 0, "denied": True, "scope_status": "unknown",
            "scope": "unknown", "source": "unbound_scope", "observed_at": None,
            "freshness": "unknown", "coverage": {"expected": 0, "checked": 0},
            "truncated": False, "error_code": "scope_unbound", "evidence": [],
            "source_evidence": [],
            "summary": "## 配置状态查询\n\n无法确认当前授权设备范围，未执行查询。",
            "citations": [], "entity_updates": {}, "fact_note": "授权范围未绑定，无法查询",
        }
    scope_label = _device_scope_label(entities, device)
    explicit_device_id = str((device or {}).get("id") or "").strip()
    title = "配置漂移检查" if kind == "config_drift" else "配置合规基线检查"
    sources = ["config_drift_results"] if kind == "config_drift" else ["compliance_findings", "compliance_runs"]
    if entities.get("scope_mode") in {"ambiguous", "unavailable"} or (
        entities.get("scope_mode") in {"explicit", "inherited"} and not explicit_device_id
    ):
        return {
            "module": kind, "status": "denied", "drift_status": "unknown",
            "matched_count": 0, "denied": True, "scope_status": "unknown",
            "scope": scope_label, "source": sources, "observed_at": None,
            "freshness": "unknown", "coverage": {"expected": 0, "checked": 0},
            "truncated": False, "error_code": "target_unavailable", "evidence": [],
            "source_evidence": [],
            "summary": f"## 配置状态查询\n\n无法在{scope_label}内确认目标设备，未查询其他设备。",
            "citations": [], "entity_updates": {}, "fact_note": "目标设备不可用或不在授权范围",
        }

    device_sql, device_params = copilot_scope.device_predicate("d")
    device_filter = f" AND ({device_sql})" if device_sql else ""
    target_filter = " AND d.id = ?" if explicit_device_id else ""
    target_params = (explicit_device_id,) if explicit_device_id else ()
    rows: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = []
    source_evidence: List[Dict[str, Any]] = []
    expected_device_ids: set[str] = set()
    covered_device_ids: set[str] = set()
    unknown_device_ids: set[str] = set()
    completed_run_scope_found = False
    completed_run_id = ""
    completed_run_at = ""
    completed_run_total_checks = 0
    completed_run_failed_checks = 0
    error_label = ""
    findings_truncated = False

    try:
        with get_db_connection() as conn:
            devices = conn.execute(
                f"SELECT d.id FROM devices d WHERE 1=1{device_filter}{target_filter}",
                (*device_params, *target_params),
            ).fetchall()
            expected_device_ids = {str(row[0]) for row in devices if row and row[0]}

            if explicit_device_id and explicit_device_id not in expected_device_ids:
                return {
                    "module": kind, "status": "denied", "drift_status": "unknown",
                    "matched_count": 0, "denied": True, "scope_status": "unknown",
                    "scope": scope_label, "source": sources, "observed_at": None,
                    "freshness": "unknown", "coverage": {"expected": 0, "checked": 0},
                    "truncated": False, "error_code": "target_out_of_scope", "evidence": [],
                    "source_evidence": [],
                    "summary": f"## {title}\n\n目标设备不存在或不在{scope_label}内，未查询其他设备。",
                    "citations": [], "entity_updates": {}, "fact_note": "目标设备不存在或不在授权范围",
                }

            if kind == "config_drift":
                ranked = conn.execute(
                    f"""
                    WITH ranked AS (
                        SELECT r.id, r.device_id, d.hostname, r.drift_status, r.added_lines,
                               r.removed_lines, r.changed_lines, r.checked_at,
                               ROW_NUMBER() OVER (
                                   PARTITION BY r.device_id
                                   ORDER BY r.checked_at DESC, r.id DESC
                               ) AS position
                        FROM config_drift_results r
                        JOIN devices d ON d.id = r.device_id
                        WHERE 1=1{device_filter}{target_filter}
                    )
                    SELECT id, device_id, hostname, drift_status, added_lines,
                           removed_lines, changed_lines, checked_at
                    FROM ranked WHERE position = 1
                    """,
                    (*device_params, *target_params),
                ).fetchall()
                for row in ranked:
                    evidence_id = str(row[0] or "")
                    device_id = str(row[1] or "")
                    state = str(row[3] or "unknown").strip().lower()
                    observed_at = str(row[7] or "") or None
                    covered_device_ids.add(device_id)
                    item = {
                        "hostname": str(row[2] or "-"), "status": state,
                        "diff": f"+{int(row[4] or 0)} / -{int(row[5] or 0)} / ~{int(row[6] or 0)}",
                        "checked_at": str(observed_at or "-")[:19].replace("T", " "),
                    }
                    if state in {"drifted", "error", "unknown"}:
                        rows.append(item)
                    if state not in {"drifted", "compliant", "in_sync", "clean", "none"}:
                        unknown_device_ids.add(device_id)
                    evidence.append({
                        "evidence_id": evidence_id, "scope": scope_label,
                        "source": "config_drift_results", "observed_at": observed_at,
                        "freshness": "unknown",
                        "data": {"device_id": device_id, "hostname": item["hostname"], "drift_status": state},
                    })
                coverage = {"expected": len(expected_device_ids), "checked": len(covered_device_ids)}
                source_evidence.append({
                    "status": "partial" if evidence else "empty",
                    "source": "config_drift_results", "scope": scope_label,
                    "evidence_id": evidence[0]["evidence_id"] if evidence else None,
                    "evidence_ids": [item["evidence_id"] for item in evidence],
                    "data": evidence, "observed_at": max((item["observed_at"] for item in evidence if item["observed_at"]), default=None),
                    "freshness": "unknown", "coverage": coverage,
                    "truncated": False, "error_code": None,
                })
            else:
                raw_findings = conn.execute(
                    f"""
                    SELECT f.id, COALESCE(d.hostname, f.device_id), f.device_id, f.severity,
                           f.category, f.title, f.status, f.last_seen_at
                    FROM compliance_findings f
                    JOIN devices d ON d.id = f.device_id
                    WHERE LOWER(COALESCE(f.status, 'open')) <> 'resolved'
                      {device_filter}{target_filter}
                    ORDER BY CASE LOWER(COALESCE(f.severity, ''))
                                 WHEN 'critical' THEN 1 WHEN 'high' THEN 2
                                 WHEN 'medium' THEN 3 ELSE 4 END,
                             f.last_seen_at DESC
                    LIMIT 101
                    """,
                    (*device_params, *target_params),
                ).fetchall()
                findings_truncated = len(raw_findings) > 100
                for row in raw_findings[:100]:
                    evidence_id = str(row[0] or "")
                    observed_at = str(row[7] or "") or None
                    item = {
                        "hostname": str(row[1] or row[2] or "-"),
                        "device_id": str(row[2] or ""),
                        "severity": str(row[3] or "-"),
                        "category": str(row[4] or "-"),
                        "title": str(row[5] or "-")[:60],
                        "status": str(row[6] or "open"),
                    }
                    rows.append(item)
                    evidence.append({
                        "evidence_id": evidence_id, "scope": scope_label,
                        "source": "compliance_findings", "observed_at": observed_at,
                        "freshness": "unknown", "data": item,
                    })

                # Filter runs in SQL by the exact authorized device set. A global
                # run has no per-device evidence, so it cannot prove a restricted
                # viewer's scope was assessed.
                if expected_device_ids:
                    scope_json = json.dumps(sorted(expected_device_ids))
                    if copilot_scope.is_restricted():
                        run_scope_filter = "AND COALESCE(scope_json::jsonb, '[]'::jsonb) @> ?::jsonb"
                    else:
                        run_scope_filter = (
                            "AND (COALESCE(scope_json::jsonb, '[]'::jsonb) = '[]'::jsonb "
                            "OR COALESCE(scope_json::jsonb, '[]'::jsonb) @> ?::jsonb)"
                        )
                    runs = conn.execute(
                        "SELECT id, scope_json, summary_json, completed_at FROM compliance_runs "
                        "WHERE LOWER(COALESCE(status, '')) = 'completed' "
                        f"{run_scope_filter} "
                        "ORDER BY completed_at DESC NULLS LAST, started_at DESC LIMIT 100",
                        (scope_json,),
                    ).fetchall()
                else:
                    runs = []

                for run in runs:
                    try:
                        run_scope = json.loads(run[1] or "[]")
                        summary = json.loads(run[2] or "{}")
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(run_scope, list) or not isinstance(summary, dict):
                        continue
                    run_device_ids = {str(value) for value in run_scope if value}
                    global_run = not run_scope and not copilot_scope.is_restricted()
                    covers_scope = expected_device_ids.issubset(run_device_ids) or global_run
                    if copilot_scope.is_restricted() and not global_run:
                        # Aggregate run summaries contain counts but no per-device
                        # result map. A superset run could disclose or affect the
                        # answer using devices outside this actor's scope.
                        covers_scope = run_device_ids == expected_device_ids
                    try:
                        total_devices = int(summary.get("total_devices") or 0)
                        total_checks = int(summary.get("total_checks") or 0)
                        failed_checks = int(summary.get("failed_checks") or 0)
                    except (TypeError, ValueError):
                        continue
                    if covers_scope and total_devices >= len(expected_device_ids):
                        completed_run_scope_found = True
                        completed_run_id = str(run[0] or "")
                        completed_run_at = str(run[3] or "") or None
                        completed_run_total_checks = total_checks
                        completed_run_failed_checks = failed_checks
                        covered_device_ids = set(expected_device_ids)
                        if completed_run_id:
                            evidence.append({
                                "evidence_id": completed_run_id, "scope": scope_label,
                                "source": "compliance_runs", "observed_at": completed_run_at,
                                "freshness": "unknown",
                                "data": {"total_devices": total_devices, "total_checks": total_checks,
                                         "failed_checks": failed_checks},
                            })
                        break

                findings_evidence = [item for item in evidence if item["source"] == "compliance_findings"]
                run_evidence = [item for item in evidence if item["source"] == "compliance_runs"]
                source_evidence.extend([
                    {
                        "status": "partial" if findings_evidence else "empty",
                        "source": "compliance_findings", "scope": scope_label,
                        "evidence_id": findings_evidence[0]["evidence_id"] if findings_evidence else None,
                        "evidence_ids": [item["evidence_id"] for item in findings_evidence],
                        "data": findings_evidence,
                        "observed_at": max((item["observed_at"] for item in findings_evidence if item["observed_at"]), default=None),
                        "freshness": "unknown", "coverage": {"expected": len(expected_device_ids), "checked": None},
                        "truncated": findings_truncated, "error_code": None,
                    },
                    {
                        "status": "partial" if run_evidence else "empty",
                        "source": "compliance_runs", "scope": scope_label,
                        "evidence_id": run_evidence[0]["evidence_id"] if run_evidence else None,
                        "evidence_ids": [item["evidence_id"] for item in run_evidence],
                        "data": run_evidence,
                        "observed_at": completed_run_at,
                        "freshness": "unknown",
                        "coverage": {"expected": len(expected_device_ids), "checked": len(covered_device_ids)},
                        "truncated": False, "error_code": None,
                    },
                ])
    except Exception as exc:
        logger.warning("Config %s query failed: %s", kind, type(exc).__name__)
        error_label = type(exc).__name__

    coverage = {"expected": len(expected_device_ids), "checked": len(covered_device_ids)}
    if error_label:
        return {
            "module": kind, "status": "error", "drift_status": "unknown",
            "matched_count": 0, "denied": False, "scope": scope_label,
            "source": sources, "observed_at": None, "freshness": "unknown",
            "coverage": coverage, "truncated": False, "error_code": "query_failed",
            "evidence": [], "source_evidence": [{
                "status": "error", "source": sources, "scope": scope_label,
                "evidence_id": None, "data": [], "observed_at": None,
                "freshness": "unknown", "coverage": coverage,
                "truncated": False, "error_code": "query_failed",
            }],
            "summary": f"## {title}（本地只读）\n\n**无法核实**：{scope_label}的数据读取失败（{error_label}），本次没有可用结论。",
            "citations": [], "entity_updates": {"last_module": kind},
            "fact_note": f"{scope_label} {kind} 查询失败，无法核实",
        }

    safe_rows = sanitize_data(rows)
    citations: List[Dict[str, Any]] = []
    observed_values = [str(item["observed_at"]) for item in evidence if item.get("observed_at")]
    observed_at = max(observed_values) if observed_values else None
    if kind == "config_drift":
        missing_device_ids = expected_device_ids - covered_device_ids
        historical_drift_count = sum(1 for item in evidence if item.get("data", {}).get("drift_status") == "drifted")
        historical_clean_count = sum(
            1 for item in evidence
            if item.get("data", {}).get("drift_status") in {"compliant", "in_sync", "clean", "none"}
        )
        is_unknown = bool(missing_device_ids or unknown_device_ids)
        if evidence:
            citations.append({"document": "Nexora config_drift_results", "document_id": "config_drift_results", "trust": "system"})
        if is_unknown:
            verdict = (
                f"**当前状态未知，扫描覆盖不完整**：{scope_label}有 "
                f"{len(missing_device_ids) + len(unknown_device_ids)} 台设备没有可确认的最近扫描状态。"
            )
        elif expected_device_ids:
            verdict = (
                f"**当前状态未知**：最近扫描记录覆盖 {len(covered_device_ids)}/{len(expected_device_ids)} 台设备；"
                "系统没有配置可用的扫描时效阈值，不能把历史结果当作当前结论。"
            )
        else:
            verdict = f"{scope_label}内没有可检查设备，未形成漂移结论。"
        lines = [f"## {title}（本地只读）", "", verdict]
        if observed_at:
            lines.append(f"最近观测时间：**{observed_at[:19].replace('T', ' ')}**；时效判定：未知（未配置阈值）。")
        if historical_drift_count:
            lines.append(f"最近扫描记录中有 **{historical_drift_count}** 台设备标记为漂移；这不是当前状态确认。")
        elif historical_clean_count:
            lines.append(f"最近扫描记录未发现漂移，覆盖 **{historical_clean_count}** 台设备；这不是当前状态确认。")
        if safe_rows:
            lines.extend(["", "| 设备 | 最近扫描记录 | 行变更 | 检查时间 |", "|---|---|---|---|"])
            lines.extend(f"| {row['hostname']} | {row['status']} | `{row['diff']}` | {row['checked_at']} |" for row in safe_rows[:20])
            if len(safe_rows) > 20:
                lines.append(f"\n仅显示 20 条，异常扫描记录共 {len(safe_rows)} 条。")
        if missing_device_ids:
            lines.append(f"\n有 {len(missing_device_ids)} 台授权范围内设备没有扫描记录。")
        lines.append("\n> 数据来源：PostgreSQL `config_drift_results` 最近一次设备扫描（0 Token）。")
        source_evidence[0]["status"] = "partial" if evidence else "empty"
    else:
        finding_count = len(safe_rows)
        findings_evidence = [item for item in evidence if item["source"] == "compliance_findings"]
        run_evidence = [item for item in evidence if item["source"] == "compliance_runs"]
        if findings_evidence:
            citations.append({"document": "Nexora compliance_findings", "document_id": "compliance_findings", "trust": "system"})
        if run_evidence:
            citations.append({"document": "Nexora compliance_runs", "document_id": "compliance_runs", "trust": "system"})
        if finding_count:
            drift_status = "drifted"
            verdict = f"**存在未关闭问题记录**：{scope_label}当前数据中有 {finding_count} 条 open、accepted 等非 resolved 状态记录。"
        elif not completed_run_scope_found:
            drift_status = "unknown"
            verdict = f"**无法确认合规状态**：{scope_label}没有覆盖当前设备范围的已完成评估记录。"
        elif completed_run_failed_checks:
            drift_status = "unknown"
            verdict = (
                f"**无法确认合规通过**：覆盖当前范围的完成评估记录显示 "
                f"{completed_run_failed_checks}/{completed_run_total_checks} 项检查未通过。"
            )
        else:
            drift_status = "unknown"
            verdict = (
                f"**当前合规状态未知**：最近完成评估时间为 {completed_run_at or '未记录'}，"
                "但系统没有配置可用的合规评估时效阈值，不能据此宣称当前合规通过。"
            )
        lines = [f"## {title}（本地只读）", "", verdict]
        if finding_count:
            lines.extend(["", "| 设备 | 级别 | 类别 | 问题 | 状态 |", "|---|---|---|---|---|"])
            lines.extend(f"| {row['hostname']} | {row['severity']} | {row['category']} | {row['title']} | {row['status']} |" for row in safe_rows[:20])
            if finding_count > 20:
                lines.append(f"\n仅显示 20 条，当前授权范围未关闭项至少 {finding_count} 条。")
        if findings_truncated:
            lines.append("\n合规问题列表超过 100 条，当前结果已截断；覆盖范围不完整。")
        if completed_run_at:
            lines.append(f"\n完成评估时间：{completed_run_at[:19].replace('T', ' ')}；时效判定：未知（未配置阈值）。")
        lines.append("\n> 数据来源：PostgreSQL `compliance_runs` 完成记录及 `compliance_findings`（0 Token）。")

    # The underlying records are useful historical evidence, but without an
    # explicit cadence the current-state conclusion itself remains unknown.
    status = "unknown" if evidence else "empty"
    updates: Dict[str, Any] = {"last_module": kind}
    if device:
        updates["active_device"] = device
    return {
        "module": kind, "status": status, "drift_status": "unknown" if kind == "config_drift" else drift_status,
        "matched_count": len(evidence), "coverage": coverage,
        "denied": False, "summary": "\n".join(lines), "citations": citations,
        "entity_updates": updates,
        "fact_note": f"{scope_label} {kind} 状态={'unknown' if kind == 'config_drift' else drift_status}，核对 {len(covered_device_ids)}/{len(expected_device_ids)} 台设备",
        "scope": scope_label, "source": sources, "observed_at": observed_at,
        "freshness": "unknown", "truncated": findings_truncated,
        "error_code": None, "evidence": evidence, "source_evidence": source_evidence,
    }


def _query_automation_inspections(query: str) -> Dict[str, Any]:
    """Module 8: Recent inspection runs & scheduled job status."""
    days = _days_from_query(query, default_days=7)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    runs: List[Dict[str, Any]] = []
    enabled_jobs = 0
    try:
        with get_db_connection() as conn:
            raw = conn.execute(
                """
                SELECT started_at, trigger_type, status, total_devices, success_count, failed_count, warning_count
                FROM inspection_runs
                WHERE started_at >= ?
                ORDER BY started_at DESC LIMIT 10
                """,
                (cutoff,),
            ).fetchall()
            for r in raw:
                runs.append({
                    "time": str(r[0] or "-")[:19].replace("T", " "),
                    "trigger": str(r[1] or "-"),
                    "status": str(r[2] or "-"),
                    "total": int(r[3] or 0),
                    "ok": int(r[4] or 0),
                    "fail": int(r[5] or 0),
                    "warn": int(r[6] or 0),
                })
            jrow = conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE enabled = 1").fetchone()
            if jrow:
                enabled_jobs = int(jrow[0] or 0)
    except Exception as exc:
        logger.warning("Automation inspection query failed: %s", type(exc).__name__)

    lines = [
        "## 自动化巡检与任务摘要（本地只读）",
        f"最近 **{days}** 天共执行巡检 **{len(runs)}** 次；当前已启用定时任务 **{enabled_jobs}** 个。",
    ]
    if runs:
        lines.extend([
            "",
            "| 开始时间 | 触发方式 | 状态 | 设备数 | 成功 | 失败 | 告警 |",
            "|---|---|---|---:|---:|---:|---:|",
        ])
        for r in runs:
            lines.append(f"| {r['time']} | {r['trigger']} | {r['status']} | {r['total']} | {r['ok']} | {r['fail']} | {r['warn']} |")
    else:
        lines.append("\n该时间窗口内暂无巡检执行记录。")
    lines.append("\n> 数据来源：PostgreSQL `inspection_runs` / `scheduled_jobs` 只读快照（0 Token）。")
    return {
        "module": "automation_inspections",
        "matched_count": len(runs),
        "denied": False,
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora inspection_runs", "document_id": "inspection_runs", "trust": "system"}],
        "entity_updates": {"last_module": "automation_inspections"},
        "fact_note": f"近 {days} 天巡检 {len(runs)} 次，启用定时任务 {enabled_jobs} 个",
    }


def _change_order_scope_denied(reason: str, scope_label: Optional[str] = None) -> Dict[str, Any]:
    scope_label = scope_label or (copilot_scope.scope_label() if copilot_scope.current_scope() is not None else "未知授权范围")
    return {
        "module": "change_orders", "matched_count": 0, "status": "denied", "denied": True,
        "scope_status": "unknown", "scope": scope_label, "source": "change_orders",
        "observed_at": None, "freshness": "unknown",
        "coverage": {"returned_count": 0, "complete": False, "query_performed": False},
        "truncated": False, "error_code": reason, "evidence": [], "source_evidence": [],
        "summary": f"## 变更工单查询\n\n无法确认当前授权设备与工单资源范围，未查询工单。",
        "citations": [], "entity_updates": {}, "fact_note": "变更工单查询因授权范围未知而拒绝",
    }


def _change_order_scope_error(scope_label: str, exc: Exception) -> Dict[str, Any]:
    observed_at = datetime.now(timezone.utc).isoformat()
    coverage = {"returned_count": 0, "limit": 15, "complete": False, "query_performed": False}
    meta = {
        "status": "error", "source": "PostgreSQL change_orders", "scope": scope_label,
        "evidence_ids": [], "data": [], "observed_at": observed_at,
        "freshness": "unknown", "coverage": coverage,
        "truncated": False, "error_code": "CHANGE_ORDER_QUERY_FAILED",
    }
    logger.warning("Change orders query failed: %s", type(exc).__name__)
    return {
        "module": "change_orders", "matched_count": 0, "status": "error", "denied": False,
        "scope": scope_label, "source": "change_orders", "observed_at": observed_at,
        "freshness": "unknown", "coverage": coverage, "truncated": False,
        "error_code": "CHANGE_ORDER_QUERY_FAILED", "evidence": [meta],
        "source_evidence": [meta],
        "summary": f"## 变更工单查询（本地只读）\n\n查询范围：**{scope_label}**。本地工单数据读取失败，不能据此认定没有匹配工单。",
        "citations": [], "entity_updates": {"last_module": "change_orders"},
        "fact_note": f"{scope_label} 变更工单查询失败，无法核实",
    }


def _authorized_change_order_devices(conn, actor: Dict[str, Any]) -> tuple[list[Dict[str, Any]], Any]:
    """Return devices in the intersection of current asset and change-order scopes."""
    if copilot_scope.current_scope() is None:
        return [], None
    asset_sql, asset_params = copilot_scope.device_predicate("d")
    resource_scope = allowed_resource_scope(conn, actor, "change_order", "view")
    resource_sql, resource_params = rack_device_scope_predicate(resource_scope, device_alias="d")
    clauses = [part for part in (asset_sql, resource_sql) if part]
    params: list[Any] = [*asset_params, *resource_params]
    if resource_scope.tenant_id:
        clauses.append("COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?")
        params.append(resource_scope.tenant_id)
    where_sql = " AND ".join(f"({part})" for part in clauses) if clauses else "1=1"
    rows = conn.execute(
        f"""
        SELECT d.id, COALESCE(d.hostname, ''), COALESCE(d.ip_address, ''),
               COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default'),
               COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, '')),
               COALESCE(d.device_group_id, '')
        FROM devices d WHERE {where_sql}
        ORDER BY d.id
        """,
        tuple(params),
    ).fetchall()
    allowed: list[Dict[str, Any]] = []
    authorized_scope_cache: Dict[tuple[str, str, str], bool] = {}
    for row in rows:
        item = {
            "id": str(row[0] or ""), "hostname": str(row[1] or ""), "ip_address": str(row[2] or ""),
            "tenant_id": str(row[3] or "tenant-default"), "site_id": str(row[4] or ""),
            "device_group_id": str(row[5] or ""),
        }
        resource_key = (item["tenant_id"], item["site_id"], item["device_group_id"])
        authorized = authorized_scope_cache.get(resource_key)
        if authorized is None:
            authorized = authorize_resource(
                actor, "change_order", "view", tenant_id=item["tenant_id"],
                site_id=item["site_id"], device_group_id=item["device_group_id"],
            )
            authorized_scope_cache[resource_key] = authorized
        if authorized:
            allowed.append(item)
    return allowed, resource_scope


def _query_change_orders(
    query: str,
    entities: Dict[str, Any],
    actor: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Module 9: Pending/device-related change orders, filtered by both scopes."""
    if not isinstance(actor, dict) or not (actor.get("id") or actor.get("user_id")) or not actor.get("role"):
        return _change_order_scope_denied("actor_unavailable")
    if copilot_scope.current_scope() is None:
        return _change_order_scope_denied("asset_scope_unbound")

    device = entities.get("device") if isinstance(entities.get("device"), dict) else None
    scope_label = _device_scope_label(entities, device)
    only_pending = any(m in str(query or "").lower() for m in ("待审批", "待审核", "审批中", "pending"))
    now = datetime.now(timezone.utc).isoformat()
    try:
        with get_db_connection() as conn:
            authorized_devices, resource_scope = _authorized_change_order_devices(conn, actor)
            authorized_ids = sorted({item["id"] for item in authorized_devices if item["id"]})
            authorized_ips = sorted({item["ip_address"] for item in authorized_devices if item["ip_address"]})
            authorized_hostnames = sorted({item["hostname"].casefold() for item in authorized_devices if item["hostname"]})
            actor_tenant = str(actor.get("tenant_id") or resource_scope.tenant_id or "").strip()
            asset_scope = copilot_scope.current_scope()
            asset_unrestricted = bool(
                asset_scope is not None
                and asset_scope.site_ids is None
                and asset_scope.device_group_ids is None
            )
            resource_unrestricted = bool(
                resource_scope.site_ids is None and resource_scope.device_group_ids is None
            )
            allow_targetless_orders = bool(
                asset_unrestricted and resource_unrestricted
                and authorize_resource(
                    actor, "change_order", "view", tenant_id=actor_tenant or None,
                )
            )
            if not authorized_devices and not allow_targetless_orders:
                return _change_order_scope_denied("change_order_scope_denied", scope_label)
            target_id = str(device.get("id") or "").strip() if device else ""
            if target_id and target_id not in set(authorized_ids):
                return _change_order_scope_denied("target_out_of_scope", scope_label)

            json_value = "COALESCE(NULLIF(co.target_devices_json, '')::jsonb, '[]'::jsonb)"
            json_array = f"CASE WHEN jsonb_typeof({json_value}) = 'array' THEN {json_value} ELSE '[]'::jsonb END"
            target_match = """(
                COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', '')) = ANY(?::text[])
                OR COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', '')) = ANY(?::text[])
                OR NULLIF(LOWER(COALESCE(t.value->>'hostname', '')), '') = ANY(?::text[])
            )"""
            target_invalid = """(
                (
                    COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', '')) IS NOT NULL
                    AND COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', '')) <> ALL(?::text[])
                )
                OR (
                    COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', '')) IS NOT NULL
                    AND COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', '')) <> ALL(?::text[])
                )
                OR (
                    NULLIF(LOWER(COALESCE(t.value->>'hostname', '')), '') IS NOT NULL
                    AND LOWER(COALESCE(t.value->>'hostname', '')) <> ALL(?::text[])
                )
                OR (
                    COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', '')) IS NULL
                    AND COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', '')) IS NULL
                    AND NULLIF(t.value->>'hostname', '') IS NULL
                )
            )"""
            where: list[str] = []
            params: list[Any] = []
            if actor_tenant:
                where.append("co.tenant_id = ?")
                params.append(actor_tenant)
            if only_pending:
                where.append("LOWER(COALESCE(co.status, '')) IN ('pending', 'pending_approval', 'submitted')")
            targeted_orders = (
                f"(jsonb_typeof({json_value}) = 'array' AND jsonb_array_length({json_array}) > 0 "
                f"AND EXISTS (SELECT 1 FROM jsonb_array_elements({json_array}) AS t(value) WHERE {target_match}) "
                f"AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements({json_array}) AS t(value) WHERE {target_invalid}))"
            )
            if allow_targetless_orders:
                no_target_orders = (
                    f"(jsonb_typeof({json_value}) = 'array' AND jsonb_array_length({json_array}) = 0)"
                )
                where.append(f"({targeted_orders} OR {no_target_orders})")
            else:
                where.append(targeted_orders)
            params.extend((authorized_ids, authorized_ips, authorized_hostnames))
            params.extend((authorized_ids, authorized_ips, authorized_hostnames))
            if target_id:
                target_ip = str(device.get("ip_address") or "").strip()
                target_hostname = str(device.get("hostname") or "").casefold()
                where.append(
                    f"EXISTS (SELECT 1 FROM jsonb_array_elements({json_array}) AS t(value) WHERE "
                    "COALESCE(NULLIF(t.value->>'id', ''), NULLIF(t.value->>'device_id', '')) = ? "
                    "OR COALESCE(NULLIF(t.value->>'ip_address', ''), NULLIF(t.value->>'ip', '')) = ? "
                    "OR LOWER(COALESCE(t.value->>'hostname', '')) = ?)"
                )
                params.extend((target_id, target_ip, target_hostname))
            where_sql = " AND ".join(where)
            raw = conn.execute(
                f"""
                SELECT co.id, co.order_number, co.title, co.order_type, co.priority, co.status,
                       co.requester_username, co.approver_username, co.updated_at, co.target_devices_json
                FROM change_orders co
                WHERE {where_sql}
                ORDER BY co.id DESC LIMIT 101
                """,
                tuple(params),
            ).fetchall()
    except Exception as exc:
        return _change_order_scope_error(scope_label, exc)

    truncated = len(raw) > 100
    rows: List[Dict[str, Any]] = []
    for item in raw[:100]:
        try:
            targets = json.loads(item[9] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            # A malformed target list cannot be safely assigned to this actor.
            continue
        if not isinstance(targets, list) or not targets:
            continue
        rows.append({
            "id": str(item[0] or ""), "no": str(item[1] or "-"), "title": str(item[2] or "-")[:50],
            "type": str(item[3] or "-"), "priority": str(item[4] or "-"), "status": str(item[5] or "-"),
            "requester": str(item[6] or "-"), "approver": str(item[7] or "-"),
            "updated_at": str(item[8] or ""),
        })
    safe_rows = sanitize_data(rows)
    source_status = "partial" if truncated else "success" if safe_rows else "empty"
    coverage = {
        "returned_count": len(safe_rows), "limit": 100, "complete": not truncated,
        "scope_filter": "all target devices must be in the intersection of asset:view and change_order:view",
    }
    evidence = [{
        "status": source_status, "source": "PostgreSQL change_orders", "scope": scope_label,
        "evidence_ids": [row.get("id") for row in safe_rows if row.get("id")],
        "data": safe_rows, "observed_at": now, "freshness": "unknown",
        "coverage": coverage, "truncated": truncated, "error_code": None,
    }]
    lines = [
        "## 变更工单查询（本地只读）",
        f"查询范围：**{scope_label}** · 共查到 **{len(safe_rows)}** 条{'待审批' if only_pending else ''}变更工单。",
    ]
    if safe_rows:
        lines.extend([
            "", "| 工单号 | 标题 | 类型 | 优先级 | 状态 | 申请人 | 审批人 | 最近更新时间 |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for row in safe_rows:
            lines.append(
                f"| `{row['no']}` | {row['title']} | {row['type']} | {row['priority']} | {row['status']} | "
                f"{row['requester']} | {row['approver']} | {row['updated_at'] or '未知'} |"
            )
    if truncated:
        lines.append("\n结果已截断：超过 100 条，当前只显示最近 100 条。")
    lines.append("\n> 数据来源：PostgreSQL `change_orders`；只返回全部目标均处于已授权设备范围的工单。")
    citations = [{"document": "Nexora change_orders", "document_id": "change_orders", "trust": "system"}] if safe_rows else []
    updates: Dict[str, Any] = {"last_module": "change_orders"}
    if device:
        updates["active_device"] = device
    return {
        "module": "change_orders", "matched_count": len(safe_rows), "status": source_status,
        "denied": False, "scope": scope_label, "source": "change_orders",
        "observed_at": now, "freshness": "unknown", "coverage": coverage,
        "truncated": truncated, "error_code": None, "evidence": evidence,
        "source_evidence": evidence, "summary": "\n".join(lines), "citations": citations,
        "entity_updates": updates,
        "fact_note": f"{scope_label} 关联变更工单 {len(safe_rows)} 条",
    }


def _query_cmdb_base(query: str) -> Dict[str, Any]:
    """Module 6: Sites, VLANs, or Credential metadata (NEVER reads secrets)."""
    q = str(query or "").lower()
    if "凭据" in q or "credential" in q:
        rows = []
        try:
            with get_db_connection() as conn:
                # Strict column whitelist: NEVER select password/private_key/snmp_community.
                raw = conn.execute(
                    "SELECT credential_name, credential_type, account_role, created_at FROM credentials ORDER BY created_at DESC LIMIT 20"
                ).fetchall()
                for r in raw:
                    rows.append((str(r[0] or "-"), str(r[1] or "-"), str(r[2] or "-"), str(r[3] or "-")[:19]))
        except Exception:
            pass
        lines = [
            "## CMDB 凭据目录概览（脱敏只读）",
            f"共登记 **{len(rows)}** 组凭据（仅展示名称与角色元数据，密码/私钥/Community 物理级隔离不读取）。",
        ]
        if rows:
            lines.extend(["", "| 凭据名称 | 类型 | 角色 | 创建时间 |", "|---|---|---|---|"])
            for r in rows:
                lines.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} |")
        lines.append("\n> 数据来源：PostgreSQL `credentials` 元数据（0 Token）。")
        return {
            "module": "credentials_meta",
            "matched_count": len(rows),
            "denied": False,
            "summary": "\n".join(lines),
            "citations": [{"document": "Nexora credentials metadata", "document_id": "credentials", "trust": "system"}],
            "entity_updates": {"last_module": "cmdb_base"},
            "fact_note": f"CMDB 凭据共 {len(rows)} 组",
        }

    # Default: sites overview
    sites = []
    try:
        with get_db_connection() as conn:
            raw = conn.execute(
                "SELECT site_code, site_name, city, status FROM sites ORDER BY site_code LIMIT 30"
            ).fetchall()
            for r in raw:
                sites.append((str(r[0] or "-"), str(r[1] or "-"), str(r[2] or "-"), str(r[3] or "active")))
    except Exception:
        pass
    lines = ["## CMDB 站点目录（本地只读）", f"当前共登记 **{len(sites)}** 个站点。"]
    if sites:
        lines.extend(["", "| 站点编号 | 站点名称 | 城市 | 状态 |", "|---|---|---|---|"])
        for s in sites:
            lines.append(f"| `{s[0]}` | {s[1]} | {s[2]} | {s[3]} |")
    lines.append("\n> 数据来源：PostgreSQL `sites` 只读快照（0 Token）。")
    return {
        "module": "cmdb_base",
        "matched_count": len(sites),
        "denied": False,
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora sites", "document_id": "sites", "trust": "system"}],
        "entity_updates": {"last_module": "cmdb_base"},
        "fact_note": f"CMDB 站点共 {len(sites)} 个",
    }


def _query_platform_audit() -> Dict[str, Any]:
    """Module 11: Platform user count & recent audit log summary (Admin only)."""
    user_count = 0
    try:
        with get_db_connection() as conn:
            urow = conn.execute("SELECT COUNT(*) FROM users").fetchone()
            if urow:
                user_count = int(urow[0] or 0)
    except Exception:
        pass
    return {
        "module": "platform_audit",
        "matched_count": user_count,
        "denied": False,
        "summary": (
            f"## 平台管理概览（本地只读）\n\n"
            f"- 当前系统登记账号总数：**{user_count}** 个。\n"
            f"- 详细权限变更与系统操作审计请在左侧「平台管理 → 审计日志」中按时间范围检索。\n\n"
            f"> 数据来源：PostgreSQL `users` 只读快照（0 Token）。"
        ),
        "citations": [{"document": "Nexora platform users", "document_id": "users", "trust": "system"}],
        "entity_updates": {"last_module": "platform_audit"},
        "fact_note": f"平台账号 {user_count} 个",
    }


def _query_device_count_summary(query: str, entities: Dict[str, Any]) -> Dict[str, Any]:
    """Concise 0-token CMDB device count & vendor/type/site distribution summary."""
    vendor = str(entities.get("vendor") or "").strip().lower() or None
    role = str(entities.get("role") or "").strip().lower() or None
    status = str(entities.get("status") or "").strip().lower() or None
    category = str(
        entities.get("device_category")
        or extract_asset_filters(query).get("device_category")
        or ""
    ).strip().lower() or None
    if any(m in str(query or "") for m in ("都在线", "全在线", "在线吗", "离线了吗")):
        status = None
    site = str(entities.get("site") or "").strip() or None

    where: List[str] = ["1=1"]
    params: List[Any] = []
    scope_sql, scope_params = copilot_scope.device_predicate("d")
    if scope_sql:
        where.append(f"({scope_sql})")
        params.extend(scope_params)
    if vendor:
        where.append("LOWER(COALESCE(d.vendor, '')) = ?")
        params.append(vendor)
    if role:
        where.append("LOWER(COALESCE(d.role, '')) = ?")
        params.append(role)
    if status:
        if status == "online":
            where.append("LOWER(COALESCE(d.status, '')) IN ('online', 'up')")
        elif status == "offline":
            where.append("LOWER(COALESCE(d.status, '')) NOT IN ('online', 'up')")
        else:
            where.append("LOWER(COALESCE(d.status, '')) = ?")
            params.append(status)
    if site:
        normalized_site = site.strip().lower()
        where.append(
            "(LOWER(COALESCE(d.site, '')) = ? "
            "OR LOWER(COALESCE(d.site_id, '')) = ? "
            "OR EXISTS ("
            "SELECT 1 FROM sites s "
            "WHERE (LOWER(s.id) = ? OR LOWER(s.site_code) = ? OR LOWER(s.site_name) = ?) "
            "AND (LOWER(COALESCE(d.site_id, '')) IN (LOWER(s.id), LOWER(s.site_code)) "
            "OR LOWER(COALESCE(d.site, '')) IN (LOWER(s.id), LOWER(s.site_code), LOWER(s.site_name)))"
            "))"
        )
        params.extend([normalized_site, normalized_site, normalized_site, normalized_site, normalized_site])

    category_expr = (
        "LOWER(COALESCE(NULLIF(BTRIM(pa.device_category), ''), "
        "NULLIF(BTRIM(d.device_category), ''), ''))"
    )
    if category:
        category_values = {
            "switch": ("switch", "switches", "l2_switch", "layer2_switch", "layer_2_switch", "l3_switch", "layer3_switch", "layer_3_switch", "network_switch"),
            "router": ("router", "routers", "gateway"),
            "firewall": ("firewall", "firewalls", "security_appliance"),
        }
        legacy_roles = {
            "switch": ("switch", "core", "access", "distribution", "dist", "aggregation", "l2", "l3switch"),
            "router": ("router", "gateway", "edge", "border"),
            "firewall": ("firewall", "security"),
        }
        canonical_values = category_values.get(category, (category,))
        placeholders = ",".join("?" for _ in canonical_values)
        category_clause = f"{category_expr} IN ({placeholders})"
        params.extend(canonical_values)
        fallback_roles = legacy_roles.get(category, ())
        if fallback_roles:
            role_placeholders = ",".join("?" for _ in fallback_roles)
            # Legacy rows sometimes have no category column value and use the
            # device's role as the old type marker. Prefer explicit category
            # metadata; consult these narrowly defined role aliases only when
            # neither the physical asset nor the device supplies a category.
            category_clause = (
                f"({category_clause} OR ({category_expr} = '' "
                f"AND LOWER(BTRIM(COALESCE(d.role, ''))) IN ({role_placeholders})))"
            )
            params.extend(fallback_roles)
        where.append(category_clause)

    where_sql = " AND ".join(where)
    rows: List[tuple] = []
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT d.hostname, d.vendor, d.role, d.status, d.site, d.model,
                       {category_expr} AS device_category
                FROM devices d
                LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                WHERE {where_sql}
                ORDER BY d.hostname ASC
                """,
                tuple(params),
            ).fetchall()
    except Exception as exc:
        logger.warning("Concise device count query failed: %s", type(exc).__name__)
        return {
            "module": "device_count_summary",
            "matched_count": 0,
            "denied": False,
            "status": "error",
            "summary": "暂时无法验证当前授权范围内的 CMDB 设备数量，请稍后重试。",
            "citations": [],
            "entity_updates": {"last_module": "device_count_summary"},
            "fact_note": "",
        }

    total = len(rows)
    online = sum(1 for r in rows if str(r[3] or "").lower() in {"online", "up"})
    offline = total - online
    filter_parts = [
        p for p in (
            vendor.upper() if vendor else None,
            {"switch": "交换机", "router": "路由器", "firewall": "防火墙"}.get(category, category),
            role,
            status,
            site,
        ) if p
    ]
    scope_desc = copilot_scope.scope_label()
    if filter_parts:
        scope_desc = f"{scope_desc}（筛选：{' · '.join(filter_parts)}）"

    if total == 0:
        summary = (
            f"PostgreSQL `devices` 当前快照中，**{scope_desc}** 条件下没有匹配的 CMDB 设备记录（0 台）。\n\n"
            f"> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。"
        )
    else:
        from collections import Counter

        v_cnt = Counter(str(r[1] or "未知") for r in rows)
        r_cnt = Counter(str(r[2] or "未知") for r in rows)
        s_cnt = Counter(str(r[4] or "未分配") for r in rows)

        v_str = "、".join(f"{k} {v} 台（{v / total * 100:.1f}%）" for k, v in v_cnt.most_common(6))
        r_str = "、".join(f"{k} {v} 台" for k, v in r_cnt.most_common(6))
        s_str = "、".join(f"{k} {v} 台" for k, v in s_cnt.most_common(6))

        lines = [
            f"PostgreSQL `devices` 当前快照中，**{scope_desc}** 匹配 **{total} 台**CMDB 设备（在线 **{online}** 台，其他状态 **{offline}** 台）：",
            "",
            f"- **厂商分布**：{v_str}",
            f"- **角色分布**：{r_str}",
            f"- **站点分布**：{s_str}",
        ]
        if total <= 10 and filter_parts:
            names = "、".join(f"`{r[0]}`" for r in rows[:10])
            lines.append(f"- **匹配设备**：{names}")
        lines.extend([
            "",
            "> 数据来源：PostgreSQL `devices` 只读快照（0 Token）。如需展开某厂商/站点明细或进一步排查，可直接追问。",
        ])
        summary = "\n".join(lines)

    return {
        "module": "device_count_summary",
        "matched_count": total,
        "denied": False,
        "status": "success" if total else "empty",
        "summary": summary,
        "citations": [{"document": "Nexora CMDB devices", "document_id": "devices", "trust": "system"}],
        "entity_updates": {"last_module": "device_count_summary", "active_device": None},
        "fact_note": f"{scope_desc} 的 CMDB 快照匹配 {total} 台设备（在线 {online} / 其他状态 {offline}）",
    }


def execute_module_bus_query(
    module: str,
    query: str,
    entities: Dict[str, Any],
    *,
    roles: Optional[Sequence[str]] = None,
    actor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute a 12-module local read-only query with RBAC enforcement (0 Token)."""
    if module in {"overview", "change_orders", "capacity_summary"}:
        actor_id = str((actor or {}).get("id") or (actor or {}).get("user_id") or "").strip()
        actor_role = str((actor or {}).get("role") or "").strip()
        if not actor_id or not actor_role:
            return _scoped_query_denied(module, "actor_unavailable")
        if copilot_scope.current_scope() is None:
            return _scoped_query_denied(module, "scope_unbound")

    # Guardrail 2: Ambiguity check
    if entities.get("scope_mode") == "ambiguous":
        cands = entities.get("ambiguous_candidates") or []
        bullet_list = "\n".join(f"- `{c}`" for c in cands)
        return {
            "module": module,
            "matched_count": 0,
            "denied": False,
            "summary": (
                f"## 请确认目标设备\n\n"
                f"上一轮结果包含多个候选设备，为避免查错对象，请指明您要查询哪一台：\n\n"
                f"{bullet_list}\n\n"
                f"> 未调用外部模型（0 Token）。"
            ),
            "citations": [],
            "entity_updates": {},
            "fact_note": "",
        }

    # Guardrail 3: RBAC check
    effective_module = "credentials_meta" if (module == "cmdb_base" and ("凭据" in query.lower() or "credential" in query.lower())) else module
    effective_roles = roles or ([str(actor.get("role"))] if isinstance(actor, dict) and actor.get("role") else None)
    if not check_module_access(effective_roles, effective_module):
        module_labels = {
            "pam_sessions": "操作工作台（PAM 登录审计）",
            "credentials_meta": "CMDB 凭据目录",
            "platform_audit": "平台管理与系统审计",
        }
        return _denied_response(effective_module, module_labels.get(effective_module, effective_module))

    device = entities.get("device")
    device_hint = (device.get("hostname") if device else None) or entities.get("explicit_ip")

    if module == "overview":
        return _query_overview(actor)
    if module == "device_count_summary":
        return _query_device_count_summary(query, entities)
    if module == "device_profile":
        return _query_device_profile(entities)
    if module == "pam_sessions":
        return _query_pam_sessions(query, entities)
    if module == "racks":
        return _query_racks(entities)
    if module in {"config_drift", "compliance"}:
        return _query_config_drift_or_compliance(module, entities)
    if module == "automation_inspections":
        return _query_automation_inspections(query)
    if module == "change_orders":
        return _query_change_orders(query, entities, actor)
    if module == "cmdb_base":
        return _query_cmdb_base(query)
    if module == "platform_audit":
        return _query_platform_audit()
    if module == "ipam_prefix":
        res = query_ipam_prefix_usage(query, prefix_hint=entities.get("prefix"), actor=actor)
        wrapped = dict(res)
        wrapped.update({
            "module": "ipam_prefix",
            "entity_updates": {"active_prefix": entities.get("prefix"), "last_module": "ipam_prefix"},
            "fact_note": f"IPAM 匹配 {res.get('matched_count', 0)} 个网段",
        })
        return wrapped
    if module == "topology_neighbors":
        res = query_topology_neighbors(query, device_hint=device_hint)
        # Extract neighbor candidates for Guardrail 2 disambiguation.
        updates: Dict[str, Any] = {"last_module": "topology_neighbors"}
        if device:
            updates["active_device"] = device
        return _wrap_local_query_result(
            "topology_neighbors", res, entity_updates=updates,
            fact_note=f"{entities.get('scope_label')} 拓扑链路 {res.get('matched_count', 0)} 条",
            default_source="topology_links",
        )
    if module == "interface_anomalies":
        res = query_interface_anomalies(query, device_hint=device_hint)
        updates = {"last_module": "interface_anomalies"}
        if device:
            updates["active_device"] = device
        return _wrap_local_query_result(
            "interface_anomalies", res, entity_updates=updates,
            fact_note=f"{entities.get('scope_label')} 接口匹配 {res.get('matched_count', 0)} 个",
            default_source="interfaces",
        )
    if module == "config_changes":
        res = query_recent_config_changes(query, device_hint=device_hint)
        updates = {"last_module": "config_changes"}
        if device:
            updates["active_device"] = device
        return _wrap_local_query_result(
            "config_changes", res, entity_updates=updates,
            fact_note=f"{entities.get('scope_label')} 近期配置记录 {res.get('matched_count', 0)} 条",
            default_source="config_backups",
        )
    if module == "capacity_summary":
        if copilot_scope.current_scope() is None or copilot_scope.is_restricted():
            return _scoped_query_denied("capacity_summary", "rack_scope_filter_unavailable")
        racks_res = _query_racks({"scope_label": entities.get("scope_label") or "全网"})
        ipam_res = query_ipam_prefix_usage(query, actor=actor)
        if ipam_res.get("denied") or ipam_res.get("status") in {"error", "unknown", "stale"}:
            return {
                **ipam_res,
                "module": "capacity_summary",
                "summary": ipam_res.get("summary") or "容量查询的 IPAM 资源范围未获验证，本次未合并其他汇总。",
                "entity_updates": {"last_module": "capacity_summary"},
                "fact_note": "容量汇总未完成：IPAM 范围或状态不可验证",
            }
        return {
            "module": "capacity_summary",
            "matched_count": racks_res["matched_count"] + ipam_res["matched_count"],
            "status": "partial" if ipam_res.get("status") == "partial" else "success" if (racks_res["matched_count"] or ipam_res["matched_count"]) else "empty",
            "denied": False,
            "summary": racks_res["summary"] + "\n\n---\n\n" + ipam_res["summary"],
            "citations": racks_res["citations"] + ipam_res["citations"],
            "scope": ipam_res.get("scope") or copilot_scope.scope_label(),
            "source": ["racks", "prefixes/ip_addresses"],
            "observed_at": ipam_res.get("observed_at"),
            "freshness": ipam_res.get("freshness") or "unknown",
            "coverage": {"racks_count": racks_res["matched_count"], "ipam": ipam_res.get("coverage")},
            "truncated": bool(ipam_res.get("truncated")),
            "error_code": ipam_res.get("error_code"),
            "evidence": list(ipam_res.get("evidence") or []),
            "source_evidence": ipam_res.get("source_evidence") or [],
            "entity_updates": {"last_module": "capacity_summary"},
            "fact_note": "容量概览（机柜 + IPAM）",
        }

    return {
        "module": module,
        "matched_count": 0,
        "denied": False,
        "summary": "## 本地只读查询\n\n暂未匹配到对应模块动作。",
        "citations": [],
        "entity_updates": {},
        "fact_note": "",
    }
