"""Deterministic, read-only local PostgreSQL operational queries (0 LLM tokens).

Covers high-frequency network operations queries directly against PostgreSQL:
1. IPAM prefix / subnet utilization (`prefixes`, `ip_addresses`)
2. Topology neighbor lookup (`topology_links`, `devices`)
3. Interface anomalies / down / admin-down snapshot (`interfaces`, `devices`)
4. Recent configuration backups / changes (`config_backups`, `devices`)
"""

from __future__ import annotations

import ipaddress
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ai.services import copilot_scope
from ai.security.sanitizer import sanitize_data
from core.rbac import authorize_resource
from core.tenant_policy import DEFAULT_TENANT_ID, tenant_scope_for_user
from database.core import get_db_connection

logger = logging.getLogger(__name__)

_CIDR_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b")
_DEVICE_TOKEN_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_-]{2,40})\b")


def _extract_cidr(text: str) -> Optional[str]:
    match = _CIDR_RE.search(str(text or ""))
    return match.group(0) if match else None


def _extract_device_hint(text: str) -> Optional[str]:
    ignore = {
        "lldp", "cdp", "ipam", "cmdb", "ospf", "bgp", "vlan", "stp", "mac", "arp",
        "crc", "down", "up", "admin", "status", "list", "show", "all", "top",
        "neighbors", "interfaces", "changes", "backup", "config",
    }
    for match in _DEVICE_TOKEN_RE.finditer(str(text or "")):
        token = match.group(1)
        if token.lower() not in ignore and (any(c.isdigit() for c in token) or "-" in token or "_" in token):
            return token
    return None


def _resolve_scoped_device_target(conn, target: str) -> tuple[bool, Optional[str]]:
    """Confirm that the current device scope is usable and resolve an exact target.

    A missing scope binding is not treated as global access.  A supplied target
    must match exactly one authorized device by ID or hostname; substring
    matches and ambiguous hostnames are deliberately rejected.
    """

    if copilot_scope.current_scope() is None:
        return False, None

    scope_sql, scope_params = copilot_scope.device_predicate("d")
    scope_clause = f"({scope_sql})" if scope_sql else "1=1"
    normalized_target = str(target or "").strip()
    if normalized_target:
        rows = conn.execute(
            f"""
            SELECT d.id
            FROM devices d
            WHERE {scope_clause}
              AND (d.id = ? OR LOWER(BTRIM(COALESCE(d.hostname, ''))) = ?)
            ORDER BY d.id
            LIMIT 2
            """,
            (*scope_params, normalized_target, normalized_target.lower()),
        ).fetchall()
        device_ids = {str(row[0]) for row in rows if row and row[0]}
        if len(device_ids) != 1:
            return False, None
        return True, next(iter(device_ids))

    visible = conn.execute(
        f"SELECT 1 FROM devices d WHERE {scope_clause} LIMIT 1",
        tuple(scope_params),
    ).fetchone()
    return visible is not None, None


def _device_scope_filter(alias: str, device_id: Optional[str] = None) -> tuple[str, tuple[Any, ...]]:
    """Build the current asset-view predicate and optional exact device filter."""

    scope_sql, scope_params = copilot_scope.device_predicate(alias)
    clauses = [f"({scope_sql})"] if scope_sql else []
    params = list(scope_params)
    if device_id:
        clauses.append(f"{alias}.id = ?")
        params.append(device_id)
    return " AND ".join(clauses) or "1=1", tuple(params)


def _scope_meta(target: str, target_device_id: Optional[str] = None) -> Dict[str, Any]:
    scope = copilot_scope.current_scope()
    if scope is None:
        return {"kind": "unknown", "label": "授权设备范围未知", "device_id": None, "fingerprint": None}
    try:
        fingerprint = copilot_scope.scope_fingerprint(scope)
    except Exception:
        fingerprint = None
    return {
        "kind": "single_device" if target_device_id else "authorized_device_set",
        "label": _scope_description(target),
        "device_id": target_device_id,
        "fingerprint": fingerprint,
    }


def _evidence_fields(
    *,
    source_key: str,
    source_label: str,
    status: str,
    scope: Dict[str, Any],
    data: List[Dict[str, Any]],
    evidence_ids: List[Any],
    coverage: Dict[str, Any],
    latest_data_at: Optional[str] = None,
    truncated: bool = False,
    error_code: Optional[str] = None,
) -> Dict[str, Any]:
    observed_datetime = datetime.now(timezone.utc)
    observed_at = observed_datetime.isoformat()
    latest = None
    if latest_data_at:
        try:
            parsed = datetime.fromisoformat(str(latest_data_at).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            latest = parsed.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            latest = None
    age_seconds = None
    if latest:
        parsed_latest = datetime.fromisoformat(latest)
        age_seconds = max(0, int((observed_datetime - parsed_latest).total_seconds()))
    freshness = {
        "status": "unknown",
        "latest_data_at": latest,
        "age_seconds": age_seconds,
        "reason": "source collection cadence is not defined; query time alone does not prove data freshness",
    }
    meta = {
        "status": status,
        "data": data,
        "evidence_ids": [str(item) for item in evidence_ids if item not in (None, "")][:40],
        "scope": dict(scope),
        "source": source_label,
        "observed_at": observed_at,
        "freshness": freshness,
        "coverage": dict(coverage),
        "truncated": bool(truncated),
        "error_code": error_code,
    }
    return {
        "status": status,
        "denied": status == "denied",
        "scope_status": "unknown" if status == "denied" else "authorized",
        "source_evidence": {source_key: meta},
        "evidence": [meta],
        "data": data,
        "evidence_ids": meta["evidence_ids"],
        "scope": dict(scope),
        "source": source_label,
        "observed_at": observed_at,
        "freshness": freshness,
        "coverage": dict(coverage),
        "truncated": bool(truncated),
        "error_code": error_code,
    }


def _scope_denied_result(title: str, source_key: str, source_label: str) -> Dict[str, Any]:
    """Return an explicit unknown when the current device scope cannot be used."""

    result = {
        "matched_count": 0,
        "summary": (
            f"## {title}\n\n无法确认当前授权设备范围或唯一目标设备，查询结果未知，"
            "未查询其他设备。"
        ),
        "citations": [],
    }
    result.update(_evidence_fields(
        source_key=source_key,
        source_label=source_label,
        status="denied",
        scope=_scope_meta(""),
        data=[], evidence_ids=[],
        coverage={"returned_count": 0, "complete": False, "query_performed": False},
        error_code="DEVICE_SCOPE_UNKNOWN",
    ))
    return result


def _scope_description(target: str) -> str:
    if target:
        return f"授权设备 `{target}`"
    return "当前授权设备范围" if copilot_scope.is_restricted() else "全网授权设备范围"


def _normalize_ipam_actor(actor: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(actor, dict):
        return None
    normalized = dict(actor)
    subject_id = str(normalized.get("id") or normalized.get("user_id") or "").strip()
    role = str(normalized.get("role") or "").strip()
    if not role:
        roles = normalized.get("roles")
        if isinstance(roles, (list, tuple)) and roles:
            role = str(roles[0] or "").strip()
    if not subject_id or not role:
        return None
    normalized["id"] = subject_id
    normalized["role"] = role
    return normalized


def _ipam_prefix_access(
    conn,
    actor: Optional[Dict[str, Any]],
) -> tuple[bool, List[tuple[str, str, str, str]]]:
    """Mirror the IPAM API's prefix:view tenant/site scope without using asset grants."""
    user = _normalize_ipam_actor(actor)
    if user is None:
        return False, []

    tenant_scope = tenant_scope_for_user(user)
    prefix_sql = (
        "SELECT id, prefix, COALESCE(NULLIF(tenant_id, ''), ?) AS tenant_id, "
        "COALESCE(site_id, '') AS site_id FROM prefixes ORDER BY id"
    )
    prefix_rows = conn.execute(prefix_sql, (DEFAULT_TENANT_ID,)).fetchall()
    site_rows = conn.execute(
        "SELECT id, COALESCE(NULLIF(tenant_id, ''), ?) AS tenant_id FROM sites ORDER BY id",
        (DEFAULT_TENANT_ID,),
    ).fetchall()

    candidate_scopes = {
        (str(row[2] or DEFAULT_TENANT_ID), str(row[3] or ""))
        for row in prefix_rows
    }
    candidate_scopes.update(
        (str(row[1] or DEFAULT_TENANT_ID), str(row[0] or ""))
        for row in site_rows
    )
    candidate_scopes.add((str(tenant_scope or user.get("tenant_id") or DEFAULT_TENANT_ID), ""))

    allowed_scopes: set[tuple[str, str]] = set()
    for tenant_id, site_id in candidate_scopes:
        if tenant_scope and tenant_id != tenant_scope:
            continue
        try:
            allowed = authorize_resource(
                user,
                "prefix",
                "view",
                tenant_id=tenant_id,
                site_id=site_id or None,
            )
        except Exception as exc:
            logger.warning("Copilot IPAM prefix authorization failed: %s", type(exc).__name__)
            continue
        if allowed:
            allowed_scopes.add((tenant_id, site_id))

    allowed_rows = [
        (str(row[0]), str(row[1] or ""), str(row[2] or DEFAULT_TENANT_ID), str(row[3] or ""))
        for row in prefix_rows
        if (str(row[2] or DEFAULT_TENANT_ID), str(row[3] or "")) in allowed_scopes
        and (not tenant_scope or str(row[2] or DEFAULT_TENANT_ID) == tenant_scope)
    ]
    return bool(allowed_scopes), allowed_rows


def _ipam_scope_result(
    *,
    status: str,
    summary: str,
    data: Optional[List[Dict[str, Any]]] = None,
    evidence_ids: Optional[List[Any]] = None,
    scope: Optional[Dict[str, Any]] = None,
    coverage: Optional[Dict[str, Any]] = None,
    error_code: Optional[str] = None,
    truncated: bool = False,
) -> Dict[str, Any]:
    safe_data = data or []
    result: Dict[str, Any] = {
        "matched_count": len(safe_data),
        "summary": summary,
        "citations": ([
            {"document": "Nexora IPAM prefixes", "document_id": "prefixes", "trust": "system"}
        ] if status in {"success", "partial"} and safe_data else []),
    }
    result.update(_evidence_fields(
        source_key="prefixes/ip_addresses",
        source_label="PostgreSQL prefixes / ip_addresses",
        status=status,
        scope=scope or {"resource": "prefix", "label": "IPAM 范围未知"},
        data=safe_data,
        evidence_ids=evidence_ids or [],
        coverage=coverage or {"returned_count": len(safe_data), "complete": status in {"success", "empty"}},
        truncated=truncated,
        error_code=error_code,
    ))
    return result


def query_ipam_prefix_usage(
    query: str,
    *,
    prefix_hint: Optional[str] = None,
    actor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Read-only IPAM usage restricted by the same prefix:view scope as the API."""
    cidr = (prefix_hint or _extract_cidr(query) or "").strip()
    rows: List[Dict[str, Any]] = []
    visible_scope_count = 0
    truncated = False
    evidence_prefix_ids: List[str] = []
    scope_meta: Dict[str, Any] = {"resource": "prefix", "kind": "authorized_prefix_set", "label": "IPAM prefix.view 授权范围"}

    if _normalize_ipam_actor(actor) is None:
        return _ipam_scope_result(
            status="denied",
            summary="## Nexora IPAM 网段利用率\n\n当前账号上下文缺失，未执行 IPAM 查询。",
            coverage={"returned_count": 0, "complete": False, "query_performed": False},
            error_code="IPAM_ACTOR_REQUIRED",
        )

    try:
        with get_db_connection() as conn:
            has_authorized_scope, allowed_prefixes = _ipam_prefix_access(conn, actor)
            if not has_authorized_scope:
                return _ipam_scope_result(
                    status="denied",
                    summary="## Nexora IPAM 网段利用率\n\n当前账号没有匹配的 `prefix.view` 授权范围，未查询 IPAM 网段。",
                    coverage={"returned_count": 0, "complete": False, "query_performed": False},
                    error_code="IPAM_PREFIX_SCOPE_DENIED",
                )

            visible_scope_count = len({(item[2], item[3]) for item in allowed_prefixes})
            all_matching = [item for item in allowed_prefixes if not cidr or item[1] == cidr]
            if cidr and not all_matching:
                # Do not distinguish an unknown CIDR from an out-of-scope CIDR.
                return _ipam_scope_result(
                    status="denied",
                    summary="## Nexora IPAM 网段利用率\n\n请求的网段未在当前 `prefix.view` 授权范围内确认，未查询其他范围。",
                    scope={**scope_meta, "kind": "single_prefix", "target": cidr},
                    coverage={"returned_count": 0, "complete": False, "query_performed": False},
                    error_code="IPAM_PREFIX_UNAVAILABLE",
                )

            allowed_ids = [item[0] for item in all_matching]
            if allowed_ids:
                # Chunk the authorized ID set to stay below PostgreSQL's bind limit.
                for offset in range(0, len(allowed_ids), 500):
                    id_chunk = allowed_ids[offset:offset + 500]
                    placeholders = ",".join("?" for _ in id_chunk)
                    target_clause = " AND prefix = ?" if cidr else ""
                    params: tuple[Any, ...] = tuple(id_chunk) + ((cidr,) if cidr else ())
                    raw_prefixes = conn.execute(
                        f"""SELECT id, prefix, name, status, gateway, description, created_at
                            FROM prefixes
                            WHERE id IN ({placeholders}){target_clause}
                            ORDER BY created_at DESC, id""",
                        params,
                    ).fetchall()
                    rows.extend({
                        "id": str(row[0] or ""),
                        "prefix": str(row[1] or ""),
                        "name": str(row[2] or row[5] or "-"),
                        "status": str(row[3] or "active"),
                        "gateway": str(row[4] or "-"),
                        "created_at": str(row[6] or ""),
                    } for row in raw_prefixes)

                rows.sort(key=lambda item: (item.get("created_at") or "", item.get("id") or ""), reverse=True)
                truncated = len(rows) > 20
                rows = rows[:20]
                for row in rows:
                    used_row = conn.execute(
                        """SELECT COUNT(*) FROM ip_addresses
                           WHERE subnet_id = ?
                             AND LOWER(COALESCE(status, 'active')) NOT IN ('deprecated', 'available', 'free')""",
                        (row["id"],),
                    ).fetchone()
                    used = int((used_row[0] if used_row else 0) or 0)
                    total_hosts = 0
                    try:
                        network = ipaddress.ip_network(row["prefix"], strict=False)
                        total_hosts = max(1, network.num_addresses - (2 if network.version == 4 and network.prefixlen < 31 else 0))
                    except ValueError:
                        total_hosts = 0
                    free = max(0, total_hosts - used) if total_hosts else 0
                    row.update({
                        "used": used,
                        "free": free,
                        "total": total_hosts,
                        "utilization_pct": round((used / total_hosts) * 100, 1) if total_hosts else 0.0,
                    })
                    evidence_prefix_ids.append(row["id"])
    except Exception as exc:
        logger.warning("Local scoped IPAM query failed: %s", type(exc).__name__)
        return _ipam_scope_result(
            status="error",
            summary="## Nexora IPAM 网段利用率\n\n本地 IPAM 只读查询失败，不能据此认定没有匹配网段。",
            scope=scope_meta,
            coverage={"returned_count": 0, "complete": False, "query_performed": False},
            error_code="IPAM_QUERY_FAILED",
        )

    safe_rows = sanitize_data(rows)
    scope_meta = {
        **scope_meta,
        "authorized_scope_count": visible_scope_count,
        "target_prefix": cidr or None,
    }
    if not safe_rows:
        target_note = (
            f"当前授权范围内未找到网段 `{cidr}`。"
            if cidr else "当前 `prefix.view` 授权范围内暂无已登记网段。"
        )
        return _ipam_scope_result(
            status="empty",
            summary=f"## Nexora IPAM 网段利用率（本地只读）\n\n{target_note}",
            scope=scope_meta,
            coverage={"returned_count": 0, "limit": 20, "complete": True, "query_performed": True},
        )

    lines = [
        "## Nexora IPAM 网段利用率（本地只读）",
        f"范围：**{scope_meta['label']}**；数据来自 PostgreSQL `prefixes` / `ip_addresses`，匹配 {len(safe_rows)} 个授权网段。采集时效未知。",
        "",
        "| 网段 | 名称/用途 | 状态 | 已用 | 可用 | 总可用数 | 利用率 |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for item in safe_rows:
        lines.append(
            f"| `{item['prefix']}` | {item['name']} | {item['status']} | {item['used']} | {item['free']} | {item['total']} | {item['utilization_pct']}% |"
        )
    if truncated:
        lines.append("\n结果已截断：只显示最新 20 个授权网段。")
    lines.append("\n注：已用数量按每条授权前缀的 `subnet_id` 统计，未调用外部大模型（0 Token）。")
    safe_status = "partial" if truncated else "success"
    result = _ipam_scope_result(
        status=safe_status,
        summary="\n".join(lines),
        data=safe_rows,
        evidence_ids=evidence_prefix_ids,
        scope=scope_meta,
        coverage={
            "returned_count": len(safe_rows), "limit": 20, "complete": not truncated,
            "basis": "prefix.view tenant/site resource scope; addresses counted by authorized prefix subnet_id",
        },
        truncated=truncated,
    )
    return result


def query_topology_neighbors(query: str, *, device_hint: Optional[str] = None) -> Dict[str, Any]:
    """Read-only LLDP/CDP topology neighbor report from PostgreSQL."""
    target = (device_hint or _extract_device_hint(query) or "").strip()
    links: List[Dict[str, Any]] = []
    limit = 50 if target else 30
    try:
        with get_db_connection() as conn:
            scope_ready, target_device_id = _resolve_scoped_device_target(conn, target)
            if not scope_ready:
                return _scope_denied_result("拓扑邻居查询", "topology_links", "PostgreSQL topology_links")

            source_scope, source_scope_params = copilot_scope.device_predicate("ds")
            target_scope, target_scope_params = copilot_scope.device_predicate("dt")
            where = [
                f"({source_scope})" if source_scope else "1=1",
                f"({target_scope})" if target_scope else "1=1",
            ]
            params: list[Any] = [*source_scope_params, *target_scope_params]
            if target_device_id:
                where.append("(tl.source_device_id = ? OR tl.target_device_id = ?)")
                params.extend((target_device_id, target_device_id))
            raw_rows = conn.execute(
                f"""
                SELECT tl.id, COALESCE(NULLIF(ds.hostname, ''), ds.id), tl.source_port,
                       COALESCE(NULLIF(dt.hostname, ''), dt.id), tl.target_port,
                       tl.discovery_source, tl.status, tl.last_seen
                FROM topology_links tl
                JOIN devices ds ON ds.id = tl.source_device_id
                JOIN devices dt ON dt.id = tl.target_device_id
                WHERE {' AND '.join(where)}
                ORDER BY tl.updated_at DESC LIMIT {limit + 1}
                """,
                tuple(params),
            ).fetchall()
            truncated = len(raw_rows) > limit
            for r in raw_rows[:limit]:
                links.append({
                    "id": str(r[0] or ""),
                    "source": str(r[1] or "-"),
                    "source_port": str(r[2] or "-"),
                    "target": str(r[3] or "-"),
                    "target_port": str(r[4] or "-"),
                    "protocol": str(r[5] or "lldp"),
                    "status": str(r[6] or "up"),
                    "last_seen": str(r[7] or ""),
                })
    except Exception as exc:
        logger.warning("Local topology neighbor query failed: %s", type(exc).__name__)
        result = {
            "matched_count": 0,
            "summary": "## Nexora 拓扑邻居查询\n\n本地拓扑表只读查询失败，请稍后重试。",
            "citations": [],
        }
        result.update(_evidence_fields(
            source_key="topology_links", source_label="PostgreSQL topology_links", status="error",
            scope=_scope_meta(target), data=[], evidence_ids=[],
            coverage={"returned_count": 0, "limit": limit, "complete": False, "query_performed": False},
            error_code="LOCAL_TOPOLOGY_QUERY_FAILED",
        ))
        return result

    safe_links = sanitize_data(links)
    scope_desc = _scope_description(target)
    scope = _scope_meta(target, target_device_id)
    truncated = bool(truncated)
    status = "partial" if truncated else "success" if safe_links else "empty"
    evidence = _evidence_fields(
        source_key="topology_links", source_label="PostgreSQL topology_links", status=status,
        scope=scope, data=safe_links,
        evidence_ids=[link.get("id") for link in links],
        latest_data_at=max((link.get("last_seen", "") for link in links if link.get("last_seen")), default=None),
        coverage={
            "returned_count": len(safe_links), "limit": limit, "complete": not truncated,
            "basis": "visible topology links after applying both endpoint device scopes",
        },
        truncated=truncated,
    )
    if not safe_links:
        note = (
            f"未找到与 `{target}` 相关的拓扑链路记录。"
            if target
            else f"{scope_desc}内暂无可见拓扑链路记录。"
        )
        return {
            "matched_count": 0,
            "summary": f"## Nexora 拓扑邻居核对（本地只读）\n\n{note}",
            "citations": [],
            **evidence,
        }

    lines = [
        "## Nexora 拓扑邻居核对（本地只读）",
        f"范围：{scope_desc}；数据来源：PostgreSQL `topology_links` 中的链路记录，共匹配 {len(safe_links)} 条。采集时效阈值未配置，不能据此断言链路当前仍在线。",
        "",
        "| 本端设备 | 本端端口 | 对端设备 | 对端端口 | 发现协议 | 数据库状态 | 最近发现时间 |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in safe_links:
        lines.append(
            f"| {item['source']} | {item['source_port']} | {item['target']} | {item['target_port']} | {item['protocol']} | {item['status']} | {item['last_seen'] or '未知'} |"
        )
    if truncated:
        lines.append(f"\n结果已截断：超过 {limit} 条可见链路，只显示前 {limit} 条。")
    lines.append("\n注：以上拓扑邻接关系由本地 PostgreSQL 直接输出，未调用外部大模型（0 Token）。")
    return {
        "matched_count": len(safe_links),
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora topology_links", "document_id": "topology_links", "trust": "system"}],
        **evidence,
    }


def query_interface_anomalies(query: str, *, device_hint: Optional[str] = None) -> Dict[str, Any]:
    """Read-only interface status / down-port snapshot from PostgreSQL."""
    target = (device_hint or _extract_device_hint(query) or "").strip()
    lower_q = str(query or "").lower()
    only_down = any(m in lower_q for m in ("down", "异常", "故障", "断开", "离线", "告警"))
    rows: List[Dict[str, Any]] = []
    total_interfaces = 0
    down_count = 0
    truncated = False
    try:
        with get_db_connection() as conn:
            scope_ready, target_device_id = _resolve_scoped_device_target(conn, target)
            if not scope_ready:
                return _scope_denied_result("接口状态查询", "interfaces", "PostgreSQL interfaces")

            device_filter, device_params = _device_scope_filter("d", target_device_id)
            where = [device_filter]
            params = list(device_params)
            where_sql = f"WHERE {' AND '.join(where)}"
            stats = conn.execute(
                f"""
                SELECT COUNT(*),
                       SUM(CASE WHEN LOWER(COALESCE(i.oper_status, 'down')) != 'up' THEN 1 ELSE 0 END)
                FROM interfaces i
                JOIN devices d ON d.id = i.device_id
                {where_sql}
                """,
                tuple(params),
            ).fetchone()
            total_interfaces = int((stats[0] if stats else 0) or 0)
            down_count = int((stats[1] if stats else 0) or 0)

            detail_where = list(where)
            if only_down:
                detail_where.append("LOWER(COALESCE(i.oper_status, 'down')) != 'up'")
            detail_where_sql = f"WHERE {' AND '.join(detail_where)}" if detail_where else ""
            raw = conn.execute(
                f"""
                SELECT i.id, COALESCE(d.hostname, i.device_id), i.interface_name, i.admin_status, i.oper_status,
                       i.interface_role, i.description, i.last_flapped
                FROM interfaces i
                JOIN devices d ON d.id = i.device_id
                {detail_where_sql}
                ORDER BY CASE WHEN LOWER(COALESCE(i.oper_status, 'down')) != 'up' THEN 0 ELSE 1 END,
                         d.hostname, i.interface_name
                LIMIT 31
                """,
                tuple(params),
            ).fetchall()
            truncated = len(raw) > 30
            for r in raw[:30]:
                rows.append({
                    "id": str(r[0] or ""),
                    "hostname": str(r[1] or "-"),
                    "interface": str(r[2] or "-"),
                    "admin": str(r[3] or "-"),
                    "oper": str(r[4] or "-"),
                    "role": str(r[5] or "-"),
                    "desc": str(r[6] or "-")[:40],
                    "last_flapped": str(r[7] or ""),
                })
    except Exception as exc:
        logger.warning("Local interface query failed: %s", type(exc).__name__)
        result = {
            "matched_count": 0,
            "summary": "## Nexora 接口状态快照\n\n本地接口表只读查询失败，请稍后重试。",
            "citations": [],
        }
        result.update(_evidence_fields(
            source_key="interfaces", source_label="PostgreSQL interfaces", status="error",
            scope=_scope_meta(target), data=[], evidence_ids=[],
            coverage={"returned_count": 0, "limit": 30, "complete": False, "query_performed": False},
            error_code="LOCAL_INTERFACE_QUERY_FAILED",
        ))
        return result

    safe_rows = sanitize_data(rows)
    scope_desc = _scope_description(target)
    scope = _scope_meta(target, target_device_id)
    evidence = _evidence_fields(
        source_key="interfaces", source_label="PostgreSQL interfaces",
        status="partial" if truncated else "success" if safe_rows else "empty",
        scope=scope, data=safe_rows,
        evidence_ids=[row.get("id") for row in rows],
        latest_data_at=max((row.get("last_flapped", "") for row in rows if row.get("last_flapped")), default=None),
        coverage={
            "total_visible_interfaces": total_interfaces, "total_non_up_interfaces": down_count,
            "returned_count": len(safe_rows), "limit": 30, "complete": not truncated,
            "basis": "interface rows have no collection timestamp; last_flapped is an event timestamp",
        },
        truncated=truncated,
    )
    lines = [
        "## Nexora 接口状态快照（本地只读）",
        f"范围：{scope_desc}；数据库记录的接口总数 **{total_interfaces}**，其中状态非 UP 的记录 **{down_count}** 个。接口表没有采集时间字段，不能据此确认设备当前状态。",
    ]
    if safe_rows:
        lines.extend([
            "",
            "| 设备 | 接口 | 管理状态 | 数据库运行状态 | 角色 | 描述 |",
            "|---|---|---|---|---|---|",
        ])
        for item in safe_rows:
            lines.append(
                f"| {item['hostname']} | {item['interface']} | {item['admin']} | {item['oper']} | {item['role']} | {item['desc']} |"
            )
    else:
        lines.append("\n当前范围内无匹配的接口记录。")
    if truncated:
        lines.append("\n接口明细已截断：超过 30 条，只显示前 30 条；上方汇总计数覆盖当前授权范围。")
    lines.append("\n注：以上是本地 PostgreSQL `interfaces` 表中存储的状态；采集时效未知，未调用外部大模型（0 Token）。")
    return {
        "matched_count": len(safe_rows),
        "summary": "\n".join(lines),
            "citations": [{"document": "Nexora interfaces", "document_id": "interfaces", "trust": "system"}] if safe_rows else [],
            **evidence,
    }


def query_recent_config_changes(query: str, *, device_hint: Optional[str] = None) -> Dict[str, Any]:
    """Read-only recent configuration backup history; it is not a change-order feed."""
    target = (device_hint or _extract_device_hint(query) or "").strip()
    lower_q = str(query or "").lower()
    days = 7
    if any(m in lower_q for m in ("24小时", "24h", "今天", "今日", "最近1天")):
        days = 1
    elif any(m in lower_q for m in ("30天", "一个月", "本月")):
        days = 30
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows: List[Dict[str, Any]] = []
    try:
        with get_db_connection() as conn:
            scope_ready, target_device_id = _resolve_scoped_device_target(conn, target)
            if not scope_ready:
                return _scope_denied_result("配置备份记录查询", "config_backups", "PostgreSQL config_backups")

            device_filter, device_params = _device_scope_filter("d", target_device_id)
            params: list[Any] = [cutoff, *device_params]
            where = ["b.backup_time >= ?", device_filter]
            raw = conn.execute(
                f"""
                SELECT b.id, COALESCE(d.hostname, b.device_id), COALESCE(d.vendor, '-'),
                       b.config_type, b.backup_time, b.config_hash
                FROM config_backups b
                JOIN devices d ON d.id = b.device_id
                WHERE {' AND '.join(where)}
                ORDER BY b.backup_time DESC LIMIT 31
                """,
                tuple(params),
            ).fetchall()
            truncated = len(raw) > 30
            for r in raw[:30]:
                rows.append({
                    "id": str(r[0] or ""),
                    "hostname": str(r[1] or "-"),
                    "vendor": str(r[2] or "-"),
                    "config_type": str(r[3] or "running"),
                    "backup_time": str(r[4] or "-"),
                    "hash": str(r[5] or "-")[:12],
                })
    except Exception as exc:
        logger.warning("Local config backup query failed: %s", type(exc).__name__)
        result = {
            "matched_count": 0,
            "summary": "## Nexora 配置备份记录\n\n本地配置备份表只读查询失败，请稍后重试。",
            "citations": [],
        }
        result.update(_evidence_fields(
            source_key="config_backups", source_label="PostgreSQL config_backups", status="error",
            scope=_scope_meta(target), data=[], evidence_ids=[],
            coverage={"window_days": days, "returned_count": 0, "limit": 30, "complete": False, "query_performed": False},
            error_code="LOCAL_CONFIG_BACKUP_QUERY_FAILED",
        ))
        return result

    safe_rows = sanitize_data(rows)
    scope_desc = _scope_description(target)
    scope = _scope_meta(target, target_device_id)
    evidence = _evidence_fields(
        source_key="config_backups", source_label="PostgreSQL config_backups",
        status="partial" if truncated else "success" if safe_rows else "empty",
        scope=scope, data=safe_rows,
        evidence_ids=[row.get("id") for row in rows],
        latest_data_at=max((row.get("backup_time", "") for row in rows if row.get("backup_time")), default=None),
        coverage={
            "window_start": cutoff, "window_days": days, "returned_count": len(safe_rows),
            "limit": 30, "complete": not truncated,
            "basis": "backup_time; backup records do not prove a configuration change",
        },
        truncated=truncated,
    )
    if not safe_rows:
        return {
            "matched_count": 0,
            "summary": f"## Nexora 配置备份记录（本地只读）\n\n{scope_desc}内最近 {days} 天未查到匹配的配置备份。此结果不能单独证明期间没有实际配置变更。",
            "citations": [],
            **evidence,
        }

    lines = [
        "## Nexora 配置备份记录（本地只读）",
        f"范围：{scope_desc}；时间窗口：最近 {days} 天；数据来源：PostgreSQL `config_backups` 只读快照，共 {len(safe_rows)} 条记录。备份记录不等同实际变更工单。",
        "",
        "| 设备 | 厂商 | 配置类型 | 备份时间 | 摘要 Hash |",
        "|---|---|---|---|---|",
    ]
    for item in safe_rows:
        lines.append(
            f"| {item['hostname']} | {item['vendor']} | {item['config_type']} | {item['backup_time']} | `{item['hash']}` |"
        )
    if truncated:
        lines.append("\n结果已截断：备份记录超过 30 条，只显示最近 30 条。")
    lines.append("\n注：以上配置记录直接来自本地 PostgreSQL，未调用外部大模型（0 Token）。")
    return {
        "matched_count": len(safe_rows),
        "summary": "\n".join(lines),
        "citations": [{"document": "Nexora config_backups", "document_id": "config_backups", "trust": "system"}],
        **evidence,
    }


def execute_local_ops_query(operation: str, query: str, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dispatch a deterministic zero-token local ops query."""
    f = filters or {}
    if operation == "ipam_prefix":
        return query_ipam_prefix_usage(query, prefix_hint=f.get("prefix"))
    if operation == "topology_neighbors":
        return query_topology_neighbors(query, device_hint=f.get("device"))
    if operation == "interface_anomalies":
        return query_interface_anomalies(query, device_hint=f.get("device"))
    if operation == "config_changes":
        return query_recent_config_changes(query, device_hint=f.get("device"))
    return {
        "matched_count": 0,
        "summary": "## 本地查询\n\n未识别的本地只读操作类型。",
        "citations": [],
    }
